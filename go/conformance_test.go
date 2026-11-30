package cs2sh

// The conformance runner: executes every case in ../conformance/cases (format
// and rules in ../conformance/README.md) against the real client, a real
// httptest server serving the canned responses, the recording fake sleeper,
// and the fake clock. The per-operation dispatch table, conformanceOps, is
// generated (ops_gen_test.go).

import (
	"bytes"
	"compress/gzip"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"iter"
	"math"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

const conformanceDir = "../conformance/cases"

type anySeq = iter.Seq2[any, error]

// conformanceOp calls one operation in each mode it supports.
type conformanceOp struct {
	response func() any // a new, empty response value
	call     func(ctx context.Context, c *Client, raw json.RawMessage) (any, error)
	pages    func(ctx context.Context, c *Client, raw json.RawMessage) (anySeq, error)
	iter     func(ctx context.Context, c *Client, raw json.RawMessage) (anySeq, error)
}

func toAnySeq[T any](s iter.Seq2[T, error]) anySeq {
	return func(yield func(any, error) bool) {
		for v, err := range s {
			if !yield(v, err) {
				return
			}
		}
	}
}

// decodeParams decodes wire-named params into v, rejecting a name v lacks.
// A nil v means the operation takes no params.
func decodeParams(raw json.RawMessage, v any) error {
	if len(bytes.TrimSpace(raw)) == 0 {
		raw = json.RawMessage("{}")
	}
	if v == nil {
		var m map[string]any
		if err := json.Unmarshal(raw, &m); err != nil {
			return err
		}
		if len(m) > 0 {
			return fmt.Errorf("operation takes no params, got %v", m)
		}
		return nil
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	return dec.Decode(v)
}

// -- case format ---------------------------------------------------------------

type confCase struct {
	ID                  string          `json:"id"`
	Operation           string          `json:"operation"`
	Mode                string          `json:"mode"`
	Take                *int            `json:"take"`
	DependsOnUnreleased bool            `json:"depends_on_unreleased"`
	Client              map[string]any  `json:"client"`
	Params              json.RawMessage `json:"params"`
	Responses           []confResponse  `json:"responses"`
	Expect              confExpect      `json:"expect"`
}

type confResponse struct {
	Status         int               `json:"status"`
	Headers        map[string]string `json:"headers"`
	Body           json.RawMessage   `json:"body"`
	BodyFixture    string            `json:"body_fixture"`
	BodyText       *string           `json:"body_text"`
	Encoding       string            `json:"encoding"`
	TransportError string            `json:"transport_error"`
}

type confExpect struct {
	Requests []confRequest    `json:"requests"`
	Result   []confCheck      `json:"result"`
	Meta     map[string]any   `json:"meta"`
	Rows     *confRows        `json:"rows"`
	Error    map[string]any   `json:"error"`
	Sleeps   []map[string]any `json:"sleeps"`
}

// confRows checks the flattener and the CSV writer (rows mode).
type confRows struct {
	Count int               `json:"count"`
	Lines map[string]string `json:"lines"`
}

type confRequest struct {
	Method        string            `json:"method"`
	Path          string            `json:"path"`
	Query         [][]string        `json:"query"`
	JSON          json.RawMessage   `json:"json"`
	Headers       map[string]string `json:"headers"`
	HeadersAbsent []string          `json:"headers_absent"`
}

type confCheck struct {
	Path        []any           `json:"path"`
	Equals      json.RawMessage `json:"equals"`
	Count       *int            `json:"count"`
	Present     *bool           `json:"present"`
	IntegerText *string         `json:"integer_text"`
}

// -- substitutions -------------------------------------------------------------

func substitute(t *testing.T, v any) any {
	switch x := v.(type) {
	case []any:
		out := make([]any, 0, len(x))
		for _, e := range x {
			if m, ok := e.(map[string]any); ok && len(m) == 1 && m["$items"] != nil {
				out = append(out, substitute(t, m).([]any)...)
				continue
			}
			out = append(out, substitute(t, e))
		}
		return out
	case map[string]any:
		if spec, ok := x["$items"].(map[string]any); ok && len(x) == 1 {
			prefix := spec["prefix"].(string)
			start, count, width := jsonInt(t, spec["start"]), jsonInt(t, spec["count"]), jsonInt(t, spec["width"])
			out := make([]any, 0, count)
			for i := start; i < start+count; i++ {
				out = append(out, fmt.Sprintf("%s%0*d", prefix, width, i))
			}
			return out
		}
		if spec, ok := x["$fixture"].(map[string]any); ok && len(x) == 1 {
			tree := decodeTree(t, readFixture(t, spec["file"].(string)))
			found, ok := walkPath(tree, spec["path"].([]any))
			if !ok {
				t.Fatalf("$fixture %v does not resolve", spec)
			}
			return found
		}
		out := make(map[string]any, len(x))
		for k, e := range x {
			out[k] = substitute(t, e)
		}
		return out
	}
	return v
}

func jsonInt(t *testing.T, v any) int {
	n, ok := v.(json.Number)
	if !ok {
		t.Fatalf("not a number: %v", v)
	}
	i, err := n.Int64()
	if err != nil {
		t.Fatalf("not an integer: %v", v)
	}
	return int(i)
}

func readFixture(t *testing.T, name string) []byte {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("testdata", name))
	if err != nil {
		t.Fatalf("fixture %s: %v", name, err)
	}
	return b
}

// decodeTree parses JSON keeping numbers as json.Number.
func decodeTree(t *testing.T, b []byte) any {
	t.Helper()
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		t.Fatalf("decode %s: %v", truncate(string(b)), err)
	}
	return v
}

func truncate(s string) string {
	if len(s) > 200 {
		return s[:200] + "..."
	}
	return s
}

// loadCase reads a case file and resolves its substitutions.
func loadCase(t *testing.T, path string) confCase {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	tree := substitute(t, decodeTree(t, raw))
	b, err := json.Marshal(tree)
	if err != nil {
		t.Fatal(err)
	}
	var c confCase
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.UseNumber()
	if err := dec.Decode(&c); err != nil {
		t.Fatalf("%s: %v", path, err)
	}
	if c.Mode == "" {
		c.Mode = "call"
	}
	return c
}

// -- the mock server ---------------------------------------------------------------

type seenRequest struct {
	method string
	path   string
	query  string
	header http.Header
	body   []byte
}

type mockServer struct {
	t         *testing.T
	responses []confResponse
	mu        sync.Mutex
	seen      []seenRequest
	extra     int // requests beyond the canned list
}

func (m *mockServer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	body, _ := io.ReadAll(r.Body)
	m.mu.Lock()
	m.seen = append(m.seen, seenRequest{r.Method, r.URL.Path, r.URL.RawQuery, r.Header.Clone(), body})
	idx := len(m.seen) - 1
	if idx >= len(m.responses) {
		m.extra++
	}
	m.mu.Unlock()
	if idx >= len(m.responses) {
		w.WriteHeader(599)
		return
	}
	resp := m.responses[idx]
	if resp.TransportError != "" {
		conn, _, err := w.(http.Hijacker).Hijack()
		if err == nil {
			_ = conn.Close()
		}
		return
	}
	var payload []byte
	isJSON := false
	switch {
	case len(resp.Body) > 0:
		payload, isJSON = resp.Body, true
	case resp.BodyFixture != "":
		payload, isJSON = readFixture(m.t, resp.BodyFixture), true
	case resp.BodyText != nil:
		payload = []byte(*resp.BodyText)
	}
	encoding := resp.Encoding
	if encoding == "" {
		encoding = "identity"
		if resp.Status >= 200 && resp.Status < 300 {
			encoding = "gzip"
		}
	}
	for k, v := range resp.Headers {
		w.Header().Set(k, v)
	}
	if isJSON {
		w.Header().Set("Content-Type", "application/json")
	}
	switch encoding {
	case "gzip":
		var buf bytes.Buffer
		zw := gzip.NewWriter(&buf)
		_, _ = zw.Write(payload)
		_ = zw.Close()
		payload = buf.Bytes()
		w.Header().Set("Content-Encoding", "gzip")
	case "corrupt_gzip":
		w.Header().Set("Content-Encoding", "gzip")
	case "identity":
	default:
		m.t.Errorf("unknown encoding %q", encoding)
	}
	w.WriteHeader(resp.Status)
	_, _ = w.Write(payload)
}

// -- the runner ----------------------------------------------------------------------

// irAuth reads each operation's auth from the IR.
func irAuth(t *testing.T) map[string]string {
	t.Helper()
	raw, err := os.ReadFile("../spec/ir.json")
	if err != nil {
		t.Fatal(err)
	}
	var ir struct {
		Operations []struct {
			ID   string `json:"id"`
			Auth string `json:"auth"`
		} `json:"operations"`
	}
	if err := json.Unmarshal(raw, &ir); err != nil {
		t.Fatal(err)
	}
	out := map[string]string{}
	for _, op := range ir.Operations {
		out[op.ID] = op.Auth
	}
	return out
}

func TestConformance(t *testing.T) {
	files, err := filepath.Glob(filepath.Join(conformanceDir, "*.json"))
	if err != nil || len(files) == 0 {
		t.Fatalf("no conformance cases in %s: %v", conformanceDir, err)
	}
	sort.Strings(files)
	auth := irAuth(t)
	var ran, unreleased int
	for _, path := range files {
		c := loadCase(t, path)
		if c.ID != strings.TrimSuffix(filepath.Base(path), ".json") {
			t.Errorf("%s: id %q does not match the file name", path, c.ID)
		}
		ran++
		if c.DependsOnUnreleased {
			unreleased++
		}
		t.Run(c.ID, func(t *testing.T) { runCase(t, c, auth) })
	}
	t.Logf("conformance: %d cases (%d on unreleased routes)", ran, unreleased)
}

func TestConformanceDispatchCoversIR(t *testing.T) {
	for id := range irAuth(t) {
		if _, ok := conformanceOps[id]; !ok {
			t.Errorf("operation %s has no dispatch entry", id)
		}
	}
}

func runCase(t *testing.T, c confCase, auth map[string]string) {
	mock := &mockServer{t: t, responses: c.Responses}
	srv := httptest.NewServer(mock)
	defer srv.Close()

	// The client sees exactly the case's environment.
	t.Setenv(apiKeyEnv, "")
	envKey := ""
	if env, ok := c.Client["env"].(map[string]any); ok {
		for k, v := range env {
			t.Setenv(k, v.(string))
			if k == apiKeyEnv {
				envKey = v.(string)
			}
		}
	}
	rec := &sleepRecorder{}
	opts := []Option{
		WithBaseURL(srv.URL),
		WithHTTPClient(&http.Client{Transport: &http.Transport{DisableKeepAlives: true}}),
		withSleeper(rec.sleep),
		withJitter(maxJitter),
	}
	key := "test-key"
	if v, ok := c.Client["api_key"]; ok {
		if v == nil {
			key = ""
		} else {
			key = v.(string)
		}
	}
	if key != "" {
		opts = append(opts, WithAPIKey(key))
	} else {
		key = envKey
	}
	if v, ok := c.Client["max_retries"]; ok {
		opts = append(opts, WithMaxRetries(jsonInt(t, v)))
	}
	if v, ok := c.Client["retry_after_cap_seconds"]; ok {
		f, _ := v.(json.Number).Float64()
		opts = append(opts, WithMaxRetryAfter(time.Duration(f*float64(time.Second))))
	}
	if v, ok := c.Client["now"]; ok {
		now, err := time.Parse(time.RFC3339, v.(string))
		if err != nil {
			t.Fatal(err)
		}
		opts = append(opts, withClock(func() time.Time { return now }))
	}
	client := New(opts...)

	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()

	result, partial, callErr := invoke(t, ctx, client, c)

	// Requests.
	mock.mu.Lock()
	seen := append([]seenRequest(nil), mock.seen...)
	mock.mu.Unlock()
	opAuth := auth[c.Operation]
	if c.Mode == "follow" {
		opAuth = "bearer"
	}
	checkRequests(t, c.Expect.Requests, seen, key, opAuth)

	// Outcome.
	if c.Expect.Error != nil {
		if callErr == nil {
			t.Fatalf("expected error %v, got success", c.Expect.Error)
		}
		checkError(t, c.Expect.Error, callErr, partial)
	} else {
		if callErr != nil {
			t.Fatalf("unexpected error: %v", callErr)
		}
		if c.Mode == "rows" {
			checkRows(t, c.Expect.Rows, result.(*Table))
		} else {
			tree := toTree(t, result)
			for _, chk := range c.Expect.Result {
				checkValue(t, "result", tree, chk)
			}
			if c.Expect.Meta != nil {
				carrier, ok := result.(metaCarrier)
				if !ok {
					t.Fatalf("result %T carries no meta", result)
				}
				checkMeta(t, c.Expect.Meta, carrier.Meta())
			}
		}
	}
	checkSleeps(t, c.Expect.Sleeps, rec.Delays())
}

// invoke runs the case's call and returns the result value (pages and iter rows
// as []any, a *Table in rows mode), the partial result carried with an error,
// and the error. In rows mode a call error is returned as is and a flattener
// error comes after the request.
func invoke(t *testing.T, ctx context.Context, client *Client, c confCase) (result any, partial any, err error) {
	if c.Mode == "follow" {
		var q LiveFollowQuery
		if derr := decodeParams(c.Params, &q); derr != nil {
			t.Fatalf("follow params: %v", derr)
		}
		res, err := client.Live.Follow(ctx, q)
		if err != nil {
			return nil, nil, err
		}
		return res, nil, nil
	}
	op, ok := conformanceOps[c.Operation]
	if !ok {
		t.Fatalf("no dispatch entry for %s", c.Operation)
	}
	switch c.Mode {
	case "call", "rows":
		res, err := op.call(ctx, client, c.Params)
		if isNilValue(res) {
			res = nil
		}
		if err != nil {
			return nil, res, err
		}
		if c.Mode == "rows" {
			table, err := Rows(res)
			if err != nil {
				return nil, nil, err
			}
			return table, nil, nil
		}
		return res, nil, nil
	case "pages", "iter":
		build := op.pages
		if c.Mode == "iter" {
			build = op.iter
		}
		if build == nil {
			t.Fatalf("%s has no %s mode", c.Operation, c.Mode)
		}
		seq, err := build(ctx, client, c.Params)
		if err != nil {
			t.Fatalf("params: %v", err)
		}
		items := []any{}
		for v, err := range seq {
			if err != nil {
				return nil, nil, err
			}
			items = append(items, v)
			if c.Take != nil && len(items) >= *c.Take {
				break
			}
		}
		return items, nil, nil
	}
	t.Fatalf("unknown mode %q", c.Mode)
	return nil, nil, nil
}

// checkRows checks the row count, then writes the table as CSV and checks that
// the text ends with CRLF, splits on CRLF exactly into count+1 lines, and has
// each listed line (negative indexes count from the end).
func checkRows(t *testing.T, want *confRows, table *Table) {
	t.Helper()
	if want == nil {
		t.Fatal("rows mode case without expect.rows")
	}
	if len(table.Rows) != want.Count {
		t.Errorf("rows: got %d, want %d", len(table.Rows), want.Count)
	}
	var buf bytes.Buffer
	if err := table.WriteCSV(&buf); err != nil {
		t.Fatalf("WriteCSV: %v", err)
	}
	text := buf.String()
	if !strings.HasSuffix(text, "\r\n") {
		t.Fatalf("csv does not end with CRLF: %q", truncate(text))
	}
	lines := strings.Split(strings.TrimSuffix(text, "\r\n"), "\r\n")
	if len(lines) != want.Count+1 {
		t.Errorf("csv lines: got %d, want %d", len(lines), want.Count+1)
	}
	indexes := make([]string, 0, len(want.Lines))
	for k := range want.Lines {
		indexes = append(indexes, k)
	}
	sort.Strings(indexes)
	for _, k := range indexes {
		i, err := strconv.Atoi(k)
		if err != nil {
			t.Fatalf("bad line index %q", k)
		}
		if i < 0 {
			i += len(lines)
		}
		if i < 0 || i >= len(lines) {
			t.Errorf("csv line %s: out of range (%d lines)", k, len(lines))
			continue
		}
		if lines[i] != want.Lines[k] {
			t.Errorf("csv line %s:\n got  %q\n want %q", k, lines[i], want.Lines[k])
		}
	}
}

func isNilValue(v any) bool {
	if v == nil {
		return true
	}
	rv := reflect.ValueOf(v)
	return rv.Kind() == reflect.Pointer && rv.IsNil()
}

// toTree serializes a result back to JSON with wire names and parses it.
func toTree(t *testing.T, v any) any {
	t.Helper()
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatalf("marshal result: %v", err)
	}
	return decodeTree(t, b)
}

// -- checks ----------------------------------------------------------------------------

func checkRequests(t *testing.T, want []confRequest, got []seenRequest, key, opAuth string) {
	t.Helper()
	if len(got) != len(want) {
		var paths []string
		for _, r := range got {
			paths = append(paths, r.method+" "+r.path+" "+string(r.body))
		}
		t.Fatalf("got %d requests, want %d:\n%s", len(got), len(want), truncate(strings.Join(paths, "\n")))
	}
	for i, w := range want {
		g := got[i]
		where := fmt.Sprintf("request %d", i)
		if g.method != w.Method || g.path != w.Path {
			t.Errorf("%s: got %s %s, want %s %s", where, g.method, g.path, w.Method, w.Path)
		}
		// Query: decoded pairs sorted by key then value; none means no query string.
		if len(w.Query) == 0 {
			if g.query != "" {
				t.Errorf("%s: unexpected query %q", where, g.query)
			}
		} else {
			vals, err := url.ParseQuery(g.query)
			if err != nil {
				t.Errorf("%s: bad query %q", where, g.query)
			}
			var pairs [][]string
			for k, vs := range vals {
				for _, v := range vs {
					pairs = append(pairs, []string{k, v})
				}
			}
			sort.Slice(pairs, func(a, b int) bool {
				if pairs[a][0] != pairs[b][0] {
					return pairs[a][0] < pairs[b][0]
				}
				return pairs[a][1] < pairs[b][1]
			})
			if !reflect.DeepEqual(pairs, w.Query) {
				t.Errorf("%s: query %v, want %v", where, pairs, w.Query)
			}
		}
		// Body.
		if len(w.JSON) == 0 {
			if len(g.body) != 0 {
				t.Errorf("%s: unexpected body %s", where, truncate(string(g.body)))
			}
		} else {
			if !jsonEqual(decodeTree(t, g.body), decodeTree(t, w.JSON)) {
				t.Errorf("%s: body\n got %s\nwant %s", where, truncate(string(g.body)), truncate(string(w.JSON)))
			}
			if ct := g.header.Get("Content-Type"); ct != "application/json" {
				t.Errorf("%s: Content-Type %q", where, ct)
			}
		}
		// Headers.
		if ae := g.header.Get("Accept-Encoding"); ae != "gzip" {
			t.Errorf("%s: Accept-Encoding %q", where, ae)
		}
		absent := map[string]bool{}
		for _, h := range w.HeadersAbsent {
			absent[http.CanonicalHeaderKey(h)] = true
			if _, ok := g.header[http.CanonicalHeaderKey(h)]; ok {
				t.Errorf("%s: header %s must be absent", where, h)
			}
		}
		if opAuth != "none" && !absent["Authorization"] {
			if a := g.header.Get("Authorization"); a != "Bearer "+key {
				t.Errorf("%s: Authorization %q, want Bearer <key>", where, a)
			}
		}
		for k, v := range w.Headers {
			if gv := g.header.Get(k); gv != v {
				t.Errorf("%s: header %s = %q, want %q", where, k, gv, v)
			}
		}
	}
}

// walkPath follows object keys and array indexes.
func walkPath(v any, path []any) (any, bool) {
	for _, step := range path {
		switch s := step.(type) {
		case string:
			m, ok := v.(map[string]any)
			if !ok {
				return nil, false
			}
			if v, ok = m[s]; !ok {
				return nil, false
			}
		case json.Number, float64:
			idx := 0
			if n, ok := s.(json.Number); ok {
				i, err := n.Int64()
				if err != nil {
					return nil, false
				}
				idx = int(i)
			} else {
				idx = int(s.(float64))
			}
			a, ok := v.([]any)
			if !ok || idx < 0 || idx >= len(a) {
				return nil, false
			}
			v = a[idx]
		default:
			return nil, false
		}
	}
	return v, true
}

func checkValue(t *testing.T, where string, tree any, chk confCheck) {
	t.Helper()
	found, ok := walkPath(tree, chk.Path)
	label := fmt.Sprintf("%s %v", where, chk.Path)
	switch {
	case chk.Present != nil:
		present := ok && found != nil
		if present != *chk.Present {
			t.Errorf("%s: present=%v, want %v (value %v)", label, present, *chk.Present, found)
		}
	case !ok:
		t.Errorf("%s: path does not resolve", label)
	case chk.Count != nil:
		n := -1
		switch x := found.(type) {
		case []any:
			n = len(x)
		case map[string]any:
			n = len(x)
		}
		if n != *chk.Count {
			t.Errorf("%s: count %d, want %d", label, n, *chk.Count)
		}
	case chk.IntegerText != nil:
		n, isNum := found.(json.Number)
		if !isNum || n.String() != *chk.IntegerText {
			t.Errorf("%s: integer text %v, want %s", label, found, *chk.IntegerText)
		}
	case len(chk.Equals) > 0:
		want := decodeTree(t, chk.Equals)
		if !jsonEqual(found, want) {
			got, _ := json.Marshal(found)
			t.Errorf("%s: got %s, want %s", label, truncate(string(got)), string(chk.Equals))
		}
	default:
		t.Errorf("%s: malformed check", label)
	}
}

// jsonEqual is deep JSON equality with numbers compared numerically.
func jsonEqual(a, b any) bool {
	switch x := a.(type) {
	case json.Number:
		y, ok := b.(json.Number)
		if !ok {
			return false
		}
		if x.String() == y.String() {
			return true
		}
		fx, err1 := x.Float64()
		fy, err2 := y.Float64()
		return err1 == nil && err2 == nil && fx == fy
	case map[string]any:
		y, ok := b.(map[string]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for k, v := range x {
			w, ok := y[k]
			if !ok || !jsonEqual(v, w) {
				return false
			}
		}
		return true
	case []any:
		y, ok := b.([]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for i := range x {
			if !jsonEqual(x[i], y[i]) {
				return false
			}
		}
		return true
	}
	return reflect.DeepEqual(a, b)
}

func checkMeta(t *testing.T, want map[string]any, got ResponseMeta) {
	t.Helper()
	intOrNil := func(p *int) any {
		if p == nil {
			return nil
		}
		return float64(*p)
	}
	floatOrNil := func(p *float64) any {
		if p == nil {
			return nil
		}
		return *p
	}
	actual := map[string]any{
		"request_id":           nilIfEmpty(got.RequestID),
		"status":               float64(got.Status),
		"rate_limit_limit":     floatOrNil(got.RateLimitLimit),
		"rate_limit_remaining": intOrNil(got.RateLimitRemaining),
		"rate_limit_reset":     intOrNil(got.RateLimitReset),
		"live_demo_limit":      intOrNil(got.LiveDemoLimit),
		"live_demo_remaining":  intOrNil(got.LiveDemoRemaining),
	}
	for k, w := range want {
		g, known := actual[k]
		if !known {
			t.Errorf("meta: unknown check %q", k)
			continue
		}
		if !scalarEqual(g, w) {
			t.Errorf("meta %s: got %v, want %v", k, g, w)
		}
	}
}

func nilIfEmpty(s string) any {
	if s == "" {
		return nil
	}
	return s
}

// scalarEqual compares a Go value (string, float64, nil) with a case value
// (string, json.Number, nil).
func scalarEqual(got, want any) bool {
	if n, ok := want.(json.Number); ok {
		f, err := n.Float64()
		g, isF := got.(float64)
		return err == nil && isF && math.Abs(f-g) < 1e-9
	}
	return reflect.DeepEqual(got, want)
}

func errorClass(err error) string {
	if errors.Is(err, ErrUsage) {
		return "usage"
	}
	if IsTransport(err) {
		return "transport"
	}
	if e, ok := AsAPIError(err); ok {
		switch {
		case e.Status == 400:
			return "validation"
		case e.Status == 401:
			return "auth"
		case e.Status == 403:
			return "forbidden"
		case e.Status == 404:
			return "not_found"
		case e.Status == 429:
			return "rate_limited"
		case e.Status >= 500 && e.Status <= 599:
			return "server"
		default:
			return "api"
		}
	}
	return "unclassified"
}

// errorKeys are the expect.error keys the case format defines.
var errorKeys = map[string]bool{
	"class": true, "status": true, "code": true, "message": true, "request_id": true,
	"details_code": true, "field": true, "allowed_values": true, "retry_after": true, "partial": true,
}

func checkError(t *testing.T, want map[string]any, err error, partial any) {
	t.Helper()
	for k := range want {
		if !errorKeys[k] {
			t.Errorf("malformed case: unknown expect.error key %q", k)
		}
	}
	if cls := errorClass(err); want["class"] != nil && cls != want["class"] {
		t.Errorf("error class %s, want %v (%v)", cls, want["class"], err)
	}
	apiErr, isAPI := AsAPIError(err)
	field := func(name string, got any) {
		w, ok := want[name]
		if !ok {
			return
		}
		if !isAPI {
			t.Errorf("error %s: not an API error: %v", name, err)
			return
		}
		if !scalarEqual(got, w) {
			t.Errorf("error %s: got %v, want %v", name, got, w)
		}
	}
	if isAPI {
		field("status", float64(apiErr.Status))
		field("code", nilIfEmpty(apiErr.Code))
		field("message", apiErr.Message)
		field("request_id", nilIfEmpty(apiErr.RequestID))
		field("details_code", nilIfEmpty(apiErr.DetailsCode))
		field("field", nilIfEmpty(apiErr.Field))
		var ra any
		if apiErr.RetryAfter != nil {
			ra = apiErr.RetryAfter.Seconds()
		}
		field("retry_after", ra)
		if w, ok := want["allowed_values"]; ok {
			var g any
			if apiErr.AllowedValues != nil {
				list := make([]any, len(apiErr.AllowedValues))
				for i, s := range apiErr.AllowedValues {
					list[i] = s
				}
				g = list
			}
			if !reflect.DeepEqual(g, w) {
				t.Errorf("error allowed_values: got %v, want %v", g, w)
			}
		}
	} else {
		for _, k := range []string{"status", "code", "request_id", "details_code", "field", "retry_after", "allowed_values"} {
			if _, ok := want[k]; ok {
				t.Errorf("error %s checked on a non-API error: %v", k, err)
			}
		}
	}
	if w, ok := want["partial"]; ok {
		if w == nil {
			if partial != nil {
				t.Errorf("error carries a partial result, want none")
			}
			return
		}
		if partial == nil {
			t.Fatalf("error carries no partial result")
		}
		tree := toTree(t, partial)
		b, _ := json.Marshal(w)
		var checks []confCheck
		dec := json.NewDecoder(bytes.NewReader(b))
		dec.UseNumber()
		if err := dec.Decode(&checks); err != nil {
			t.Fatal(err)
		}
		for _, chk := range checks {
			checkValue(t, "partial", tree, chk)
		}
	}
}

func checkSleeps(t *testing.T, want []map[string]any, got []time.Duration) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("sleeps %v, want %v", got, want)
	}
	for i, w := range want {
		g := got[i].Seconds()
		if s, ok := w["seconds"].(json.Number); ok {
			f, _ := s.Float64()
			if math.Abs(g-f) > 1e-9 {
				t.Errorf("sleep %d: %v, want %vs", i, got[i], f)
			}
			continue
		}
		lo, _ := w["min"].(json.Number).Float64()
		hi, _ := w["max"].(json.Number).Float64()
		if g < lo-1e-9 || g > hi+1e-9 {
			t.Errorf("sleep %d: %v outside [%v, %v]", i, got[i], lo, hi)
		}
	}
}
