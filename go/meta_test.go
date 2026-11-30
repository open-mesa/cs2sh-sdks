package cs2sh

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
)

func TestResponseMetaFromHeaders(t *testing.T) {
	body := gzipCompress(loadFixture(t, "fx.json"))
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := w.Header()
		h.Set("X-Request-ID", "req-123")
		h.Set("X-RateLimit-Limit", "0.5")
		h.Set("X-RateLimit-Remaining", "0")
		h.Set("X-RateLimit-Reset", "117")
		h.Set("X-Live-Demo-Limit", "20")
		h.Set("X-Live-Demo-Remaining", "19")
		healthOK(w, body)
	}))
	t.Cleanup(srv.Close)

	resp, err := newTestClient(srv).FX(context.Background())
	if err != nil {
		t.Fatalf("FX: %v", err)
	}
	m := resp.Meta()
	if m.RequestID != "req-123" || m.Status != http.StatusOK {
		t.Fatalf("RequestID/Status = %q/%d", m.RequestID, m.Status)
	}
	if m.RateLimitLimit == nil || *m.RateLimitLimit != 0.5 {
		t.Fatalf("RateLimitLimit = %v, want 0.5", m.RateLimitLimit)
	}
	wantIntPtr(t, m.RateLimitRemaining, 0)
	wantIntPtr(t, m.RateLimitReset, 117)
	wantIntPtr(t, m.LiveDemoLimit, 20)
	wantIntPtr(t, m.LiveDemoRemaining, 19)
}

func TestResponseMetaAbsentAndMalformedHeaders(t *testing.T) {
	body := gzipCompress(loadFixture(t, "fx.json"))
	malformed := map[string]string{
		"X-RateLimit-Limit":     "lots",
		"X-RateLimit-Remaining": "-1",
		"X-RateLimit-Reset":     "1.5",
		"X-Live-Demo-Limit":     "NaN",
	}
	for name, headers := range map[string]map[string]string{"absent": nil, "malformed": malformed} {
		t.Run(name, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				for k, v := range headers {
					w.Header().Set(k, v)
				}
				healthOK(w, body)
			}))
			t.Cleanup(srv.Close)
			resp, err := newTestClient(srv).FX(context.Background())
			if err != nil {
				t.Fatalf("FX: %v", err)
			}
			m := resp.Meta()
			if m.Status != 200 || m.RequestID != "" || m.RateLimitLimit != nil || m.RateLimitRemaining != nil ||
				m.RateLimitReset != nil || m.LiveDemoLimit != nil || m.LiveDemoRemaining != nil {
				t.Fatalf("meta = %+v, want status 200 and every header field unset", m)
			}
		})
	}
}

// irChunked reads which operations take a chunked item list.
func irChunked(t *testing.T) map[string]bool {
	t.Helper()
	raw, err := os.ReadFile("../spec/ir.json")
	if err != nil {
		t.Fatal(err)
	}
	var ir struct {
		Operations []struct {
			ID       string          `json:"id"`
			Chunking json.RawMessage `json:"chunking"`
		} `json:"operations"`
	}
	if err := json.Unmarshal(raw, &ir); err != nil {
		t.Fatal(err)
	}
	out := map[string]bool{}
	for _, op := range ir.Operations {
		out[op.ID] = string(op.Chunking) != "null" && len(op.Chunking) > 0
	}
	return out
}

// Every operation, and every page of a paginated one, returns a response
// whose Meta is filled from the HTTP response it came from.
func TestEveryEndpointExposesMeta(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Request-ID", "rid:"+r.Method+" "+r.URL.Path)
		w.Header().Set("X-RateLimit-Remaining", "5")
		healthOK(w, gzipCompress([]byte(`{}`)))
	}))
	t.Cleanup(srv.Close)
	c := newTestClient(srv)
	ctx := context.Background()
	chunked := irChunked(t)
	check := func(id string, v any) {
		t.Helper()
		carrier, ok := v.(metaCarrier)
		if !ok {
			t.Errorf("%s: %T does not carry meta", id, v)
			return
		}
		meta := carrier.Meta()
		if !strings.HasPrefix(meta.RequestID, "rid:") || meta.Status != 200 {
			t.Errorf("%s: meta = %+v, want the response's request id and status 200", id, meta)
		}
		if meta.RateLimitRemaining == nil || *meta.RateLimitRemaining != 5 {
			t.Errorf("%s: RateLimitRemaining = %v, want 5", id, meta.RateLimitRemaining)
		}
	}
	for id, op := range conformanceOps {
		if _, ok := op.response().(metaCarrier); !ok {
			t.Errorf("%s: response type %T does not embed respMeta", id, op.response())
		}
		params := json.RawMessage(`{}`)
		if chunked[id] {
			params = json.RawMessage(`{"items":["AK-47 | Redline (Field-Tested)"]}`)
		}
		resp, err := op.call(ctx, c, params)
		if err != nil {
			t.Errorf("%s: %v", id, err)
			continue
		}
		check(id, resp)
		if op.pages != nil {
			seq, err := op.pages(ctx, c, params)
			if err != nil {
				t.Fatal(err)
			}
			for page, err := range seq {
				if err != nil {
					t.Errorf("%s pages: %v", id, err)
					break
				}
				check(id+" page", page)
			}
		}
	}
}

// Meta is response metadata, not data: it never appears in JSON output.
func TestResponseMetaNotSerialized(t *testing.T) {
	var resp FXResponse
	if err := json.Unmarshal(loadFixture(t, "fx.json"), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Meta() != (ResponseMeta{}) {
		t.Fatalf("decoding alone must not set meta: %+v", resp.Meta())
	}
	resp.setMeta(ResponseMeta{RequestID: "secret-rid", Status: 200})
	out, err := json.Marshal(resp)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	for _, bad := range []string{"secret-rid", "respMeta", "RequestID", `"meta"`} {
		if strings.Contains(string(out), bad) {
			t.Fatalf("serialized response contains %q: %s", bad, out)
		}
	}
}
