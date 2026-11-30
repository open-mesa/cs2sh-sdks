package cs2sh

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func makeItems(n int) []string {
	xs := make([]string, n)
	for i := range xs {
		xs[i] = fmt.Sprintf("item-%05d", i)
	}
	return xs
}

func mustJSON(t *testing.T, v any) []byte {
	t.Helper()
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	return b
}

func TestNormalizeItems(t *testing.T) {
	got := normalizeItems([]string{" a ", "a", "b", "", "  ", "b ", "c"})
	// trims each, de-dupes preserving first occurrence, and DROPS empty/
	// whitespace-only names entirely (S2): the "" and "  " entries disappear.
	want := []string{"a", "b", "c"}
	if len(got) != len(want) {
		t.Fatalf("normalizeItems = %v, want %v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("normalizeItems[%d] = %q, want %q (full: %v)", i, got[i], want[i], got)
		}
	}

	if len(normalizeItems(nil)) != 0 {
		t.Fatal("normalizeItems(nil) should be empty")
	}
	if len(normalizeItems([]string{})) != 0 {
		t.Fatal("normalizeItems([]) should be empty")
	}
	if r := normalizeItems([]string{"  x  ", "x"}); len(r) != 1 || r[0] != "x" {
		t.Fatalf("normalizeItems dedupe = %v, want [x]", r)
	}
	// All-whitespace input normalizes to empty (S2 regression: previously kept
	// a single "" entry).
	if r := normalizeItems([]string{"", "  ", "\t", " \n "}); len(r) != 0 {
		t.Fatalf("normalizeItems(all-whitespace) = %v, want []", r)
	}
	// A real name mixed with empties keeps only the real name.
	if r := normalizeItems([]string{"", "real", "  "}); len(r) != 1 || r[0] != "real" {
		t.Fatalf("normalizeItems(mixed) = %v, want [real]", r)
	}
}

func TestChunkItems(t *testing.T) {
	if defaultChunkSize != 100 {
		t.Fatalf("defaultChunkSize = %d, want 100", defaultChunkSize)
	}
	cases := []struct {
		n    int
		want []int // expected per-chunk sizes
	}{
		{0, nil},
		{1, []int{1}},
		{99, []int{99}},
		{100, []int{100}},
		{101, []int{100, 1}},
		{250, []int{100, 100, 50}},
	}
	for _, tc := range cases {
		t.Run(fmt.Sprintf("n=%d", tc.n), func(t *testing.T) {
			in := makeItems(tc.n)
			chunks := chunkItems(in, defaultChunkSize)
			if len(chunks) != len(tc.want) {
				t.Fatalf("chunk count = %d, want %d", len(chunks), len(tc.want))
			}
			var flat []string
			for i, ch := range chunks {
				if len(ch) != tc.want[i] {
					t.Fatalf("chunk[%d] size = %d, want %d", i, len(ch), tc.want[i])
				}
				flat = append(flat, ch...)
			}
			// concatenation must reproduce the input in order.
			if len(flat) != tc.n {
				t.Fatalf("flattened length = %d, want %d", len(flat), tc.n)
			}
			for i := range flat {
				if flat[i] != in[i] {
					t.Fatalf("flattened[%d] = %q, want %q", i, flat[i], in[i])
				}
			}
		})
	}
}

func TestChunkedMergesItemsAndErrors(t *testing.T) {
	items := makeItems(250) // -> 3 chunks: 100, 100, 50

	// Each chunk gets a distinct response (unique item key + unique error) so the
	// merge is observable.
	bodies := make([][]byte, 3)
	for i := 0; i < 3; i++ {
		r := LatestPricesResponse{
			ResponseTime: "t",
			Currency:     "USD",
			Items:        map[string]Item{fmt.Sprintf("merged-%d", i): {MarketHashName: fmt.Sprintf("merged-%d", i)}},
			Errors:       []ItemError{{Item: fmt.Sprintf("bad-%d", i), Code: "unknown_item", Message: "x"}},
		}
		bodies[i] = gzipBytes(t, mustJSON(t, r))
	}

	var mu sync.Mutex
	var chunkSizes []int
	var idx int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rb, _ := io.ReadAll(r.Body)
		var ib LatestPricesParams
		_ = json.Unmarshal(rb, &ib)
		mu.Lock()
		chunkSizes = append(chunkSizes, len(ib.Items))
		mu.Unlock()
		i := int(atomic.AddInt32(&idx, 1)) - 1
		if i >= len(bodies) {
			i = len(bodies) - 1
		}
		w.Header().Set("Content-Encoding", "gzip")
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write(bodies[i])
	}))
	t.Cleanup(srv.Close)
	c := newTestClient(srv)

	resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err != nil {
		t.Fatalf("Prices.Latest error: %v", err)
	}

	mu.Lock()
	sizes := append([]int(nil), chunkSizes...)
	mu.Unlock()
	if len(sizes) != 3 || sizes[0] != 100 || sizes[1] != 100 || sizes[2] != 50 {
		t.Fatalf("chunk sizes = %v, want [100 100 50]", sizes)
	}
	if len(resp.Items) != 3 {
		t.Fatalf("merged items = %d, want 3", len(resp.Items))
	}
	if len(resp.Errors) != 3 {
		t.Fatalf("merged errors = %d, want 3", len(resp.Errors))
	}
}

func TestChunkedDeduplicatesBeforeChunking(t *testing.T) {
	base := makeItems(100)
	items := append(append([]string{}, base...), base[:50]...) // 150 entries, 50 dupes -> 100 unique

	body := gzipBytes(t, mustJSON(t, LatestPricesResponse{
		Currency: "USD",
		Items:    map[string]Item{"x": {MarketHashName: "x"}},
	}))
	var calls int32
	var mu sync.Mutex
	var sizes []int
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rb, _ := io.ReadAll(r.Body)
		var ib LatestPricesParams
		_ = json.Unmarshal(rb, &ib)
		mu.Lock()
		sizes = append(sizes, len(ib.Items))
		mu.Unlock()
		atomic.AddInt32(&calls, 1)
		w.Header().Set("Content-Encoding", "gzip")
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write(body)
	}))
	t.Cleanup(srv.Close)
	c := newTestClient(srv)

	if _, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items}); err != nil {
		t.Fatalf("Prices.Latest error: %v", err)
	}
	if got := atomic.LoadInt32(&calls); got != 1 {
		t.Fatalf("calls = %d, want 1 (150 entries dedupe to 100 -> single chunk)", got)
	}
	mu.Lock()
	got := append([]int(nil), sizes...)
	mu.Unlock()
	if len(got) != 1 || got[0] != 100 {
		t.Fatalf("chunk sizes = %v, want [100]", got)
	}
}

func TestChunkedErrNoItems(t *testing.T) {
	srv, rec := newFixtureServer(t, loadFixture(t, "latest-prices.json"))
	c := newTestClient(srv)

	// nil, empty, and all-whitespace inputs all normalize to empty and must fail
	// fast with ErrNoItems before any network I/O (S2).
	for _, empty := range [][]string{nil, {}, {"", "  ", "\t"}, {" "}} {
		resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: empty})
		if !errors.Is(err, ErrNoItems) {
			t.Fatalf("Prices.Latest(%v) error = %v, want ErrNoItems", empty, err)
		}
		if resp != nil {
			t.Fatalf("Prices.Latest(%v) resp = %+v, want nil", empty, resp)
		}
	}
	if rec.Count() != 0 {
		t.Fatalf("no HTTP request should be made for empty items, got %d", rec.Count())
	}
}

// scriptedReply is one scripted HTTP response for a sequential-chunk test
// server. body is written verbatim; when gzipHeader is set the body must already
// be gzip-encoded (matching the API, which gzips 2xx dumps but never errors).
type scriptedReply struct {
	status     int
	body       []byte
	gzipHeader bool
}

// newScriptedServer replies to successive requests with replies[0], replies[1],
// … (clamping to the last entry), recording every request.
func newScriptedServer(t *testing.T, replies []scriptedReply) (*httptest.Server, *recordedRequest) {
	t.Helper()
	rec := &recordedRequest{}
	var idx int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		rec.record(r, body)
		i := int(atomic.AddInt32(&idx, 1)) - 1
		if i >= len(replies) {
			i = len(replies) - 1
		}
		rep := replies[i]
		w.Header().Set("Content-Type", "application/json")
		if rep.gzipHeader {
			w.Header().Set("Content-Encoding", "gzip")
		}
		w.WriteHeader(rep.status)
		_, _ = w.Write(rep.body)
	}))
	t.Cleanup(srv.Close)
	return srv, rec
}

// okLatestReply builds a gzipped 200 latest-prices reply carrying the given item
// keys and per-item (partial-success) error items.
func okLatestReply(t *testing.T, itemKeys, errItems []string) scriptedReply {
	t.Helper()
	r := LatestPricesResponse{ResponseTime: "t", Currency: "USD", Items: map[string]Item{}}
	for _, k := range itemKeys {
		r.Items[k] = Item{MarketHashName: k}
	}
	for _, e := range errItems {
		r.Errors = append(r.Errors, ItemError{Item: e, Code: "unknown_item", Message: "partial"})
	}
	return scriptedReply{status: 200, body: gzipBytes(t, mustJSON(t, r)), gzipHeader: true}
}

// TestChunkedFoldsAllInvalid400 (S1-a, S1-e): a multi-chunk call whose second
// chunk fails all-invalid (400 with details.errors) keeps the first chunk's
// items and folds the second chunk's per-item errors, preserving request order.
func TestChunkedFoldsAllInvalid400(t *testing.T) {
	items := makeItems(150) // -> chunks of 100, 50

	chunk2Err := `{"error":"validation_error","message":"all requested items are invalid","details":{"errors":[` +
		`{"item":"c2-a","code":"invalid_format","message":"bad"},` +
		`{"item":"c2-b","code":"invalid_format","message":"bad"}]}}`
	srv, rec := newScriptedServer(t, []scriptedReply{
		okLatestReply(t, []string{"c1-item"}, []string{"c1-err"}),
		{status: 400, body: []byte(chunk2Err)},
	})
	c := newTestClient(srv)

	resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err != nil {
		t.Fatalf("multi-chunk all-invalid second chunk must NOT raise, got %v", err)
	}
	if rec.Count() != 2 {
		t.Fatalf("expected 2 chunk requests, got %d", rec.Count())
	}
	if _, ok := resp.Items["c1-item"]; !ok || len(resp.Items) != 1 {
		t.Fatalf("first chunk items lost: %+v", resp.Items)
	}
	// Order: chunk1's partial error, then chunk2's two folded detail errors.
	wantOrder := []string{"c1-err", "c2-a", "c2-b"}
	if len(resp.Errors) != len(wantOrder) {
		t.Fatalf("merged errors = %d, want %d: %+v", len(resp.Errors), len(wantOrder), resp.Errors)
	}
	for i, w := range wantOrder {
		if resp.Errors[i].Item != w {
			t.Fatalf("errors[%d].Item = %q, want %q (order not preserved): %+v", i, resp.Errors[i].Item, w, resp.Errors)
		}
	}
	if resp.Errors[1].Code != "invalid_format" {
		t.Fatalf("folded detail error code = %q, want invalid_format", resp.Errors[1].Code)
	}
}

// TestChunkedFoldsAllMissing404 (S1-b): second chunk all-missing (404 with
// details.errors) folds rather than discarding the first chunk's data.
func TestChunkedFoldsAllMissing404(t *testing.T) {
	items := makeItems(150)

	chunk2Err := `{"error":"not_found","message":"no requested items found in latest cache; try /history","details":{"errors":[` +
		`{"item":"miss-1","code":"not_in_cache","message":"gone"}]}}`
	srv, rec := newScriptedServer(t, []scriptedReply{
		okLatestReply(t, []string{"c1-item"}, nil),
		{status: 404, body: []byte(chunk2Err)},
	})
	c := newTestClient(srv)

	resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err != nil {
		t.Fatalf("multi-chunk all-missing second chunk must NOT raise, got %v", err)
	}
	if rec.Count() != 2 {
		t.Fatalf("expected 2 chunk requests, got %d", rec.Count())
	}
	if _, ok := resp.Items["c1-item"]; !ok {
		t.Fatalf("first chunk items lost: %+v", resp.Items)
	}
	if len(resp.Errors) != 1 || resp.Errors[0].Item != "miss-1" || resp.Errors[0].Code != "not_in_cache" {
		t.Fatalf("folded 404 errors = %+v, want [miss-1/not_in_cache]", resp.Errors)
	}
}

// TestChunkedSynthesizesWhenDetailsMissing (S1 defensive): a foldable error
// that omits details.errors synthesizes one ItemError per name in that chunk.
func TestChunkedSynthesizesWhenDetailsMissing(t *testing.T) {
	items := makeItems(150)

	srv := func() *httptest.Server {
		s, _ := newScriptedServer(t, []scriptedReply{
			okLatestReply(t, []string{"c1-item"}, nil),
			{status: 404, body: []byte(`{"error":"not_found","message":"no requested items found in latest cache; try /history"}`)},
		})
		return s
	}()
	c := newTestClient(srv)

	resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err != nil {
		t.Fatalf("foldable 404 without details must not raise, got %v", err)
	}
	// Chunk 2 has 50 items -> 50 synthesized errors, each carrying the server
	// message and the per-endpoint default code (not_in_cache for latest).
	if len(resp.Errors) != 50 {
		t.Fatalf("synthesized errors = %d, want 50", len(resp.Errors))
	}
	for _, e := range resp.Errors {
		if e.Code != ItemErrorCodeNotInCache {
			t.Fatalf("synthesized code = %q, want not_in_cache", e.Code)
		}
		if e.Message == "" || e.Item == "" {
			t.Fatalf("synthesized error missing item/message: %+v", e)
		}
	}
}

// TestChunkedNonFoldableErrorRaises (S1-c): a non-foldable error (403) in any
// chunk stops the batch immediately, even after an earlier success. The error is
// returned; the chunks already fetched come back alongside it.
func TestChunkedNonFoldableErrorRaises(t *testing.T) {
	items := makeItems(150)

	srv, rec := newScriptedServer(t, []scriptedReply{
		okLatestReply(t, []string{"c1-item"}, nil),
		{status: 403, body: []byte(`{"error":"forbidden","message":"Your plan only has access to latest endpoints."}`)},
	})
	c := newTestClient(srv)

	resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err == nil {
		t.Fatal("non-foldable 403 must raise even though chunk 1 succeeded")
	}
	if !IsForbidden(err) {
		t.Fatalf("expected forbidden error, got %v", err)
	}
	if resp == nil {
		t.Fatal("chunk 1 succeeded, so the partial response must be returned alongside the error")
	}
	if _, ok := resp.Items["c1-item"]; !ok || len(resp.Items) != 1 {
		t.Fatalf("partial response items = %+v, want chunk 1's item", resp.Items)
	}
	if rec.Count() != 2 {
		t.Fatalf("expected 2 requests before the abort, got %d", rec.Count())
	}
}

// TestChunkedFoldInChunk1ThenSuccessKeepsEnvelope (A3): when the FIRST chunk
// fails foldable and a later chunk succeeds, the merged response keeps the
// successful chunk's envelope scalars (never a zero-value accumulator) and the
// folded errors are prepended, preserving request order.
func TestChunkedFoldInChunk1ThenSuccessKeepsEnvelope(t *testing.T) {
	items := makeItems(150) // -> chunks of 100, 50

	chunk1Err := `{"error":"validation_error","message":"all requested items are invalid","details":{"errors":[` +
		`{"item":"c1-a","code":"invalid_format","message":"bad"},` +
		`{"item":"c1-b","code":"invalid_format","message":"bad"}]}}`
	srv, rec := newScriptedServer(t, []scriptedReply{
		{status: 400, body: []byte(chunk1Err)},
		okLatestReply(t, []string{"c2-item"}, []string{"c2-err"}),
	})
	c := newTestClient(srv)

	resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err != nil {
		t.Fatalf("foldable first chunk + successful second must NOT raise, got %v", err)
	}
	if rec.Count() != 2 {
		t.Fatalf("expected 2 chunk requests, got %d", rec.Count())
	}
	// The envelope must come from the real chunk-2 response, not a zero value.
	if resp.ResponseTime != "t" || resp.Currency != "USD" {
		t.Fatalf("envelope lost: response_time=%q currency=%q", resp.ResponseTime, resp.Currency)
	}
	if _, ok := resp.Items["c2-item"]; !ok || len(resp.Items) != 1 {
		t.Fatalf("second chunk items = %+v, want [c2-item]", resp.Items)
	}
	// Chunk 1's folded errors are prepended before chunk 2's partial error.
	wantOrder := []string{"c1-a", "c1-b", "c2-err"}
	if len(resp.Errors) != len(wantOrder) {
		t.Fatalf("merged errors = %d, want %d: %+v", len(resp.Errors), len(wantOrder), resp.Errors)
	}
	for i, w := range wantOrder {
		if resp.Errors[i].Item != w {
			t.Fatalf("errors[%d].Item = %q, want %q (order not preserved): %+v", i, resp.Errors[i].Item, w, resp.Errors)
		}
	}
}

// TestChunkedReturnsPartialOnNonFoldableError (A3): a mid-batch 500 after a
// successful chunk returns BOTH the error and the merged partial response
// carrying the already-fetched chunk with its envelope.
func TestChunkedReturnsPartialOnNonFoldableError(t *testing.T) {
	items := makeItems(150)

	srv, _ := newScriptedServer(t, []scriptedReply{
		okLatestReply(t, []string{"c1-item"}, []string{"c1-err"}),
		{status: 500, body: []byte(`{"error":"internal_error","message":"boom"}`)},
	})
	c := newTestClient(srv, WithMaxRetries(0))

	resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err == nil {
		t.Fatal("mid-batch 500 must return an error")
	}
	apiErr, ok := AsAPIError(err)
	if !ok || apiErr.Status != 500 {
		t.Fatalf("expected the 500 APIError, got %v", err)
	}
	if resp == nil {
		t.Fatal("partial response must be non-nil after a successful first chunk")
	}
	if _, ok := resp.Items["c1-item"]; !ok || len(resp.Items) != 1 {
		t.Fatalf("partial items = %+v, want chunk 1's item", resp.Items)
	}
	if resp.ResponseTime != "t" || resp.Currency != "USD" {
		t.Fatalf("partial envelope lost: response_time=%q currency=%q", resp.ResponseTime, resp.Currency)
	}
	if len(resp.Errors) != 1 || resp.Errors[0].Item != "c1-err" {
		t.Fatalf("partial errors = %+v, want chunk 1's partial error", resp.Errors)
	}
}

// TestChunkedNilPartialWhenNoSuccess (A3): a non-foldable failure before any
// chunk succeeded returns a nil response alongside the error.
func TestChunkedNilPartialWhenNoSuccess(t *testing.T) {
	items := makeItems(150)

	srv, _ := newScriptedServer(t, []scriptedReply{
		{status: 500, body: []byte(`{"error":"internal_error","message":"boom"}`)},
	})
	c := newTestClient(srv, WithMaxRetries(0))

	resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err == nil {
		t.Fatal("expected the 500 to be returned")
	}
	if resp != nil {
		t.Fatalf("no chunk succeeded, so the partial response must be nil, got %+v", resp)
	}
}

// TestChunkedNonAllInvalid400Raises (S1): a 400 that is NOT all-invalid (no
// details.errors, a different message, for example a bad interval) is non-foldable.
func TestChunkedNonAllInvalid400Raises(t *testing.T) {
	items := makeItems(150)

	srv, _ := newScriptedServer(t, []scriptedReply{
		okLatestReply(t, []string{"c1-item"}, nil),
		{status: 400, body: []byte(`{"error":"validation_error","message":"invalid interval; allowed: 5m,30m,1h,1d"}`)},
	})
	c := newTestClient(srv)

	_, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err == nil {
		t.Fatal("a non-all-invalid 400 must raise, not fold")
	}
	if !IsValidation(err) {
		t.Fatalf("expected validation error, got %v", err)
	}
}

// TestChunkedSingleAllInvalidStillRaises (S1-d): the back-compat invariant:
// a single (<=100-item) all-invalid 400 still raises because zero chunks
// succeeded.
func TestChunkedSingleAllInvalidStillRaises(t *testing.T) {
	items := makeItems(50) // one chunk

	chunkErr := `{"error":"validation_error","message":"all requested items are invalid","details":{"errors":[{"item":"x","code":"invalid_format","message":"bad"}]}}`
	srv, rec := newScriptedServer(t, []scriptedReply{{status: 400, body: []byte(chunkErr)}})
	c := newTestClient(srv)

	resp, err := (c).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err == nil {
		t.Fatal("single all-invalid chunk must still raise (zero chunks succeeded)")
	}
	if !IsValidation(err) {
		t.Fatalf("expected validation error, got %v", err)
	}
	if resp != nil {
		t.Fatalf("expected nil response, got %+v", resp)
	}
	if rec.Count() != 1 {
		t.Fatalf("expected exactly 1 request, got %d", rec.Count())
	}
}

func TestMergeFunctions(t *testing.T) {
	t.Run("latest", func(t *testing.T) {
		dst := &LatestPricesResponse{}
		dst.mergeChunk(&LatestPricesResponse{
			Items:  map[string]Item{"a": {MarketHashName: "a"}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&LatestPricesResponse{
			Items:  map[string]Item{"b": {MarketHashName: "b"}},
			Errors: []ItemError{{Item: "e2"}},
		})
		if len(dst.Items) != 2 || len(dst.Errors) != 2 {
			t.Fatalf("latest merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})

	t.Run("history", func(t *testing.T) {
		dst := &HistoryResponse{}
		dst.mergeChunk(&HistoryResponse{
			Items:  map[string]HistoryItem{"a": {MarketHashName: "a"}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&HistoryResponse{Items: map[string]HistoryItem{"b": {}}})
		if len(dst.Items) != 2 || len(dst.Errors) != 1 {
			t.Fatalf("history merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})

	t.Run("archiveHistory", func(t *testing.T) {
		dst := &ArchiveHistoryResponse{}
		dst.mergeChunk(&ArchiveHistoryResponse{
			Items:  map[string]ArchiveHistoryItem{"a": {MarketHashName: "a"}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&ArchiveHistoryResponse{Items: map[string]ArchiveHistoryItem{"b": {}}})
		if len(dst.Items) != 2 || len(dst.Errors) != 1 {
			t.Fatalf("archive history merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})

	t.Run("archiveCSFloat", func(t *testing.T) {
		dst := &ArchiveCSFloatResponse{}
		dst.mergeChunk(&ArchiveCSFloatResponse{
			Items:  map[string]ArchiveCSFloatItem{"a": {MarketHashName: "a"}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&ArchiveCSFloatResponse{Items: map[string]ArchiveCSFloatItem{"b": {}}})
		if len(dst.Items) != 2 || len(dst.Errors) != 1 {
			t.Fatalf("archive csfloat merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})

	t.Run("archiveSteam", func(t *testing.T) {
		dst := &ArchiveSteamResponse{}
		dst.mergeChunk(&ArchiveSteamResponse{
			Items:  map[string]ArchiveSteamItem{"a": {MarketHashName: "a"}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&ArchiveSteamResponse{Items: map[string]ArchiveSteamItem{"b": {}}})
		if len(dst.Items) != 2 || len(dst.Errors) != 1 {
			t.Fatalf("archive steam merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})

	t.Run("buffHistory", func(t *testing.T) {
		dst := &BuffMarketHistoryResponse{}
		dst.mergeChunk(&BuffMarketHistoryResponse{
			Items:  map[string]BuffMarketHistoryItem{"a": {MarketHashName: "a"}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&BuffMarketHistoryResponse{Items: map[string]BuffMarketHistoryItem{"b": {}}})
		if len(dst.Items) != 2 || len(dst.Errors) != 1 {
			t.Fatalf("buff history merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})

	t.Run("steamHistory", func(t *testing.T) {
		dst := &SteamOrderbookHistoryResponse{}
		dst.mergeChunk(&SteamOrderbookHistoryResponse{
			Items:  map[string]SteamOrderbookHistoryItem{"a": {Count: 1}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&SteamOrderbookHistoryResponse{Items: map[string]SteamOrderbookHistoryItem{"b": {}}})
		if len(dst.Items) != 2 || len(dst.Errors) != 1 {
			t.Fatalf("steam history merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})

	t.Run("csfloatHistory", func(t *testing.T) {
		dst := &CSFloatBuyOrdersHistoryResponse{}
		dst.mergeChunk(&CSFloatBuyOrdersHistoryResponse{
			Items:  map[string]CSFloatBuyOrdersHistoryItem{"a": {MarketHashName: "a"}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&CSFloatBuyOrdersHistoryResponse{Items: map[string]CSFloatBuyOrdersHistoryItem{"b": {}}})
		if len(dst.Items) != 2 || len(dst.Errors) != 1 {
			t.Fatalf("csfloat history merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})

	t.Run("archiveBuff", func(t *testing.T) {
		dst := &ArchiveBuffResponse{}
		dst.mergeChunk(&ArchiveBuffResponse{
			Items:  map[string]ArchiveBuffItem{"a": {MarketHashName: "a"}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&ArchiveBuffResponse{Items: map[string]ArchiveBuffItem{"b": {}}})
		if len(dst.Items) != 2 || len(dst.Errors) != 1 {
			t.Fatalf("archive buff merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})

	t.Run("archiveYoupin", func(t *testing.T) {
		dst := &ArchiveYoupinResponse{}
		dst.mergeChunk(&ArchiveYoupinResponse{
			Items:  map[string]ArchiveYoupinItem{"a": {MarketHashName: "a"}},
			Errors: []ItemError{{Item: "e1"}},
		})
		dst.mergeChunk(&ArchiveYoupinResponse{Items: map[string]ArchiveYoupinItem{"b": {}}})
		if len(dst.Items) != 2 || len(dst.Errors) != 1 {
			t.Fatalf("archive youpin merge = %d items / %d errors", len(dst.Items), len(dst.Errors))
		}
	})
}

// A request naming only a Doppler phase returns its BASE key with an empty base
// series and just that phase (checked live on prices/history, archive/buff and
// market/csfloat/history). When the base item and its phase land in different
// chunks, both chunks return the same key; the merge must keep the base series
// and union the variants instead of letting the later chunk overwrite the
// earlier one. Both chunk orders are covered.
func TestChunkedCombinesBaseKeyAcrossChunks(t *testing.T) {
	const base = "X"
	full := HistoryItem{
		MarketHashName: base,
		Count:          2,
		Data:           []HistoryBucket{{Bucket: "b1"}, {Bucket: "b2"}},
		Variants:       map[string]HistoryVariant{"Phase 1": {DisplayName: "Phase 1", Count: 1}},
	}
	phaseOnly := HistoryItem{
		MarketHashName: base,
		Count:          0,
		Data:           []HistoryBucket{},
		Variants:       map[string]HistoryVariant{"Ruby": {DisplayName: "Ruby", Count: 1}},
	}
	reply := func(it HistoryItem) scriptedReply {
		r := HistoryResponse{ResponseTime: "t", Currency: "USD", Items: map[string]HistoryItem{base: it}}
		return scriptedReply{status: 200, body: gzipBytes(t, mustJSON(t, r)), gzipHeader: true}
	}

	for name, order := range map[string][2]HistoryItem{
		"base first":  {full, phaseOnly},
		"phase first": {phaseOnly, full},
	} {
		t.Run(name, func(t *testing.T) {
			srv, rec := newScriptedServer(t, []scriptedReply{reply(order[0]), reply(order[1])})
			c := newTestClient(srv)
			resp, err := c.Prices.History(context.Background(), PricesHistoryParams{Items: makeItems(150), Start: "2026-01-01"})
			if err != nil {
				t.Fatalf("History error: %v", err)
			}
			if rec.Count() != 2 {
				t.Fatalf("expected 2 chunk requests, got %d", rec.Count())
			}
			got := resp.Items[base]
			if got.Count != 2 || len(got.Data) != 2 {
				t.Fatalf("base series lost: count=%d data=%d, want 2/2", got.Count, len(got.Data))
			}
			if _, ok := got.Variants["Phase 1"]; !ok {
				t.Fatalf("Phase 1 variant lost: %v", got.Variants)
			}
			if _, ok := got.Variants["Ruby"]; !ok {
				t.Fatalf("Ruby variant lost: %v", got.Variants)
			}
		})
	}
}

// Every variant-bearing item type combines a colliding key; the shapes differ
// (Data/Count, BUFF Buckets, Youpin Intervals), so each absorb is checked.
func TestMergeCombinesCollidingVariantItems(t *testing.T) {
	t.Run("buffHistory buckets", func(t *testing.T) {
		dst := &BuffMarketHistoryResponse{Items: map[string]BuffMarketHistoryItem{
			"X": {Variants: map[string]BuffMarketHistoryVariant{"Ruby": {}}},
		}}
		dst.mergeChunk(&BuffMarketHistoryResponse{Items: map[string]BuffMarketHistoryItem{
			"X": {Buckets: []BuffMarketHistoryBucket{{BucketID: "base"}}, Variants: map[string]BuffMarketHistoryVariant{"Phase 2": {}}},
		}})
		got := dst.Items["X"]
		if len(got.Buckets) != 1 || len(got.Variants) != 2 {
			t.Fatalf("buff merge kept %d buckets / %d variants, want 1/2", len(got.Buckets), len(got.Variants))
		}
	})

	t.Run("archiveYoupin intervals", func(t *testing.T) {
		dst := &ArchiveYoupinResponse{Items: map[string]ArchiveYoupinItem{
			"X": {Intervals: ArchiveYoupinIntervals{H1: &ArchiveYoupinSeries{Count: 3}}, Variants: map[string]ArchiveYoupinVariant{"Phase 1": {}}},
		}}
		dst.mergeChunk(&ArchiveYoupinResponse{Items: map[string]ArchiveYoupinItem{
			"X": {Intervals: ArchiveYoupinIntervals{}, Variants: map[string]ArchiveYoupinVariant{"Ruby": {}}},
		}})
		got := dst.Items["X"]
		if got.Intervals.H1 == nil || got.Intervals.H1.Count != 3 || len(got.Variants) != 2 {
			t.Fatalf("youpin merge kept intervals %+v / %d variants", got.Intervals, len(got.Variants))
		}
		// An empty intervals object on the earlier entry is replaced (R10).
		empty := &ArchiveYoupinResponse{Items: map[string]ArchiveYoupinItem{"X": {Variants: map[string]ArchiveYoupinVariant{"Ruby": {}}}}}
		empty.mergeChunk(&ArchiveYoupinResponse{Items: map[string]ArchiveYoupinItem{
			"X": {Intervals: ArchiveYoupinIntervals{H4: &ArchiveYoupinSeries{Count: 2}}, Variants: map[string]ArchiveYoupinVariant{"Ruby": {Name: "later"}, "Phase 1": {}}},
		}})
		got = empty.Items["X"]
		if got.Intervals.H4 == nil || len(got.Variants) != 2 || got.Variants["Ruby"].Name != "" {
			t.Fatalf("empty intervals not replaced, or the earlier variant lost: %+v", got)
		}
	})

	t.Run("data series types", func(t *testing.T) {
		archive := &ArchiveHistoryResponse{Items: map[string]ArchiveHistoryItem{"X": {Variants: map[string]ArchiveHistoryVariant{"Ruby": {}}}}}
		archive.mergeChunk(&ArchiveHistoryResponse{Items: map[string]ArchiveHistoryItem{"X": {Count: 1, Data: []ArchiveHistoryBucket{{}}, Variants: map[string]ArchiveHistoryVariant{"Phase 1": {}}}}})
		if it := archive.Items["X"]; it.Count != 1 || len(it.Variants) != 2 {
			t.Fatalf("archive history merge: count=%d variants=%d", it.Count, len(it.Variants))
		}

		csf := &ArchiveCSFloatResponse{Items: map[string]ArchiveCSFloatItem{"X": {Variants: map[string]ArchiveCSFloatVariant{"Ruby": {}}}}}
		csf.mergeChunk(&ArchiveCSFloatResponse{Items: map[string]ArchiveCSFloatItem{"X": {Count: 1, Data: []ArchiveCSFloatBucket{{}}, Variants: map[string]ArchiveCSFloatVariant{"Phase 1": {}}}}})
		if it := csf.Items["X"]; it.Count != 1 || len(it.Variants) != 2 {
			t.Fatalf("archive csfloat merge: count=%d variants=%d", it.Count, len(it.Variants))
		}

		buff := &ArchiveBuffResponse{Items: map[string]ArchiveBuffItem{"X": {Count: 1, Data: []ArchiveBuffPoint{{}}, Variants: map[string]ArchiveBuffVariant{"Ruby": {}}}}}
		buff.mergeChunk(&ArchiveBuffResponse{Items: map[string]ArchiveBuffItem{"X": {Variants: map[string]ArchiveBuffVariant{"Phase 1": {}}}}})
		if it := buff.Items["X"]; it.Count != 1 || len(it.Variants) != 2 {
			t.Fatalf("archive buff merge: count=%d variants=%d", it.Count, len(it.Variants))
		}

		book := &CSFloatBuyOrdersHistoryResponse{Items: map[string]CSFloatBuyOrdersHistoryItem{"X": {Variants: map[string]CSFloatBuyOrdersHistoryVariant{"Ruby": {}}}}}
		book.mergeChunk(&CSFloatBuyOrdersHistoryResponse{Items: map[string]CSFloatBuyOrdersHistoryItem{"X": {Count: 1, Data: []CSFloatBuyOrdersHistoryPoint{{}}, Variants: map[string]CSFloatBuyOrdersHistoryVariant{"Phase 1": {}}}}})
		if it := book.Items["X"]; it.Count != 1 || len(it.Variants) != 2 {
			t.Fatalf("csfloat history merge: count=%d variants=%d", it.Count, len(it.Variants))
		}
	})
}

// Every chunked operation carries its fold codes from the IR: a details-less
// all-missing 404 synthesizes not_in_archive on the archives and not_in_cache
// elsewhere; an all-invalid 400 synthesizes invalid_format.
func TestFoldCodesPerOperation(t *testing.T) {
	for op, want := range map[*operation]ItemErrorCode{
		opPricesLatest:         ItemErrorCodeNotInCache,
		opPricesHistory:        ItemErrorCodeNotInCache,
		opMarketBuffHistory:    ItemErrorCodeNotInCache,
		opMarketSteamHistory:   ItemErrorCodeNotInCache,
		opMarketCSFloatHistory: ItemErrorCodeNotInCache,
		opArchiveHistory:       ItemErrorCodeNotInArchive,
		opArchiveCSFloat:       ItemErrorCodeNotInArchive,
		opArchiveSteam:         ItemErrorCodeNotInArchive,
		opArchiveBuff:          ItemErrorCodeNotInArchive,
		opArchiveYoupin:        ItemErrorCodeNotInArchive,
	} {
		if op.chunk == nil {
			t.Fatalf("%s is not chunked", op.id)
		}
		if ItemErrorCode(op.chunk.missingCode) != want || ItemErrorCode(op.chunk.invalidCode) != ItemErrorCodeInvalidFormat {
			t.Errorf("%s: fold codes %q/%q, want %q/invalid_format", op.id, op.chunk.missingCode, op.chunk.invalidCode, want)
		}
		if op.chunk.size != defaultChunkSize || op.chunk.itemsField != "items" {
			t.Errorf("%s: chunk spec %+v", op.id, op.chunk)
		}
	}
}

// chunkIndexOf maps a chunk's first item name (item-00000, item-00100, ...)
// back to its chunk index.
func chunkIndexOf(t *testing.T, body []byte) int {
	t.Helper()
	var ib LatestPricesParams
	if err := json.Unmarshal(body, &ib); err != nil || len(ib.Items) == 0 {
		t.Errorf("chunk body not parseable: %v", err)
		return 0
	}
	var n int
	if _, err := fmt.Sscanf(ib.Items[0], "item-%05d", &n); err != nil {
		t.Errorf("unexpected first item %q", ib.Items[0])
		return 0
	}
	return n / defaultChunkSize
}

// TestChunkedSendsChunksSequentially: chunks go one at a time, in order.
// The server holds each request briefly and records how many were in flight,
// so a concurrent sender is caught even when it happens to finish in order.
func TestChunkedSendsChunksSequentially(t *testing.T) {
	items := makeItems(350) // -> 4 chunks: 100, 100, 100, 50

	var (
		mu          sync.Mutex
		inFlight    int
		maxInFlight int
		order       []int
	)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		idx := chunkIndexOf(t, body)
		mu.Lock()
		inFlight++
		if inFlight > maxInFlight {
			maxInFlight = inFlight
		}
		order = append(order, idx)
		mu.Unlock()
		time.Sleep(20 * time.Millisecond)
		mu.Lock()
		inFlight--
		mu.Unlock()
		b, _ := json.Marshal(LatestPricesResponse{
			ResponseTime: "t",
			Currency:     "USD",
			Items:        map[string]Item{fmt.Sprintf("merged-%d", idx): {}},
			Errors:       []ItemError{{Item: fmt.Sprintf("bad-%d", idx), Code: "unknown_item"}},
		})
		w.Header().Set("Content-Encoding", "gzip")
		_, _ = w.Write(gzipCompress(b))
	}))
	t.Cleanup(srv.Close)

	resp, err := (newTestClient(srv)).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err != nil {
		t.Fatalf("postChunked: %v", err)
	}
	mu.Lock()
	defer mu.Unlock()
	if maxInFlight != 1 {
		t.Fatalf("max chunk requests in flight = %d, want 1 (sequential)", maxInFlight)
	}
	if !reflect.DeepEqual(order, []int{0, 1, 2, 3}) {
		t.Fatalf("chunk send order = %v, want [0 1 2 3]", order)
	}
	wantErrs := []string{"bad-0", "bad-1", "bad-2", "bad-3"}
	for i, w := range wantErrs {
		if resp.Errors[i].Item != w {
			t.Fatalf("errors[%d] = %q, want %q: %+v", i, resp.Errors[i].Item, w, resp.Errors)
		}
	}
	if len(resp.Items) != 4 {
		t.Fatalf("merged items = %d, want 4", len(resp.Items))
	}
}

// TestChunkedMetaIsLastSuccessfulChunk: the merged response carries the
// meta of the last chunk that succeeded, not the first, and a later folded
// chunk failure does not replace it.
func TestChunkedMetaIsLastSuccessfulChunk(t *testing.T) {
	items := makeItems(250) // -> 3 chunks

	var n int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.ReadAll(r.Body)
		i := atomic.AddInt32(&n, 1)
		w.Header().Set("X-Request-ID", fmt.Sprintf("req-%d", i))
		w.Header().Set("X-RateLimit-Remaining", fmt.Sprint(10-i))
		if i == 3 {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusNotFound)
			_, _ = w.Write([]byte(`{"error":"not_found","message":"no requested items found in latest cache"}`))
			return
		}
		b, _ := json.Marshal(LatestPricesResponse{ResponseTime: "t", Currency: "USD",
			Items: map[string]Item{fmt.Sprintf("k-%d", i): {}}})
		w.Header().Set("Content-Encoding", "gzip")
		_, _ = w.Write(gzipCompress(b))
	}))
	t.Cleanup(srv.Close)

	resp, err := (newTestClient(srv)).Prices.Latest(context.Background(), LatestPricesParams{Items: items})
	if err != nil {
		t.Fatalf("postChunked: %v", err)
	}
	m := resp.Meta()
	if m.RequestID != "req-2" || m.Status != http.StatusOK {
		t.Fatalf("merged meta = %+v, want the last successful chunk's (req-2, 200)", m)
	}
	if m.RateLimitRemaining == nil || *m.RateLimitRemaining != 8 {
		t.Fatalf("merged RateLimitRemaining = %v, want chunk 2's 8", m.RateLimitRemaining)
	}
	if len(resp.Errors) != 50 {
		t.Fatalf("folded 404 chunk errors = %d, want 50", len(resp.Errors))
	}
}

// TestRequestsPerSecondPacing (B7): WithRequestsPerSecond spaces physical sends
// by at least the configured minimum interval, observed server-side.
func TestRequestsPerSecondPacing(t *testing.T) {
	var mu sync.Mutex
	var arrivals []time.Time
	body := gzipCompress(loadFixture(t, "health.json"))
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		arrivals = append(arrivals, time.Now())
		mu.Unlock()
		w.Header().Set("Content-Encoding", "gzip")
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write(body)
	}))
	t.Cleanup(srv.Close)

	c := New(WithBaseURL(srv.URL), WithHTTPClient(srv.Client()), WithRequestsPerSecond(50)) // 20ms interval
	for i := 0; i < 3; i++ {
		if _, err := c.Health(context.Background()); err != nil {
			t.Fatalf("health %d: %v", i, err)
		}
	}

	mu.Lock()
	defer mu.Unlock()
	if len(arrivals) != 3 {
		t.Fatalf("expected 3 requests, got %d", len(arrivals))
	}
	for i := 1; i < len(arrivals); i++ {
		if gap := arrivals[i].Sub(arrivals[i-1]); gap < 15*time.Millisecond {
			t.Fatalf("requests %d->%d only %v apart, want >= ~20ms", i-1, i, gap)
		}
	}
}

// TestChunkedParentContextCancelled: a caller-cancelled context surfaces as
// its own error (never a silent nil/nil, never a TransportError), with no
// partial response and no request sent.
func TestChunkedParentContextCancelled(t *testing.T) {
	srv, rec := newFixtureServer(t, loadFixture(t, "latest-prices.json"))
	c := newTestClient(srv)

	ctx, cancel := context.WithCancel(context.Background())
	cancel()

	resp, err := (c).Prices.Latest(ctx, LatestPricesParams{Items: makeItems(150)})
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("expected context.Canceled, got %v", err)
	}
	if IsTransport(err) {
		t.Fatalf("caller cancellation must not be a TransportError: %v", err)
	}
	if resp != nil {
		t.Fatalf("no chunk succeeded, want nil response, got %+v", resp)
	}
	if n := rec.Count(); n != 0 {
		t.Fatalf("requests sent after cancellation = %d, want 0", n)
	}
}
