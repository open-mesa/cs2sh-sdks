package cs2sh

import (
	"bytes"
	"compress/gzip"
	"embed"
	"encoding/json"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
)

// fixtureFS holds the golden API responses copied verbatim from
// ../shared/fixtures/. Tests decode these to verify model parsing.
//
//go:embed testdata/*.json
var fixtureFS embed.FS

// loadFixture reads a fixture file from the embedded testdata directory.
func loadFixture(t *testing.T, name string) []byte {
	t.Helper()
	b, err := fixtureFS.ReadFile("testdata/" + name)
	if err != nil {
		t.Fatalf("load fixture %q: %v", name, err)
	}
	return b
}

// gzipBytes gzip-compresses b, failing the test on error.
func gzipBytes(t *testing.T, b []byte) []byte {
	t.Helper()
	var buf bytes.Buffer
	w := gzip.NewWriter(&buf)
	if _, err := w.Write(b); err != nil {
		t.Fatalf("gzip write: %v", err)
	}
	if err := w.Close(); err != nil {
		t.Fatalf("gzip close: %v", err)
	}
	return buf.Bytes()
}

// gzipCompress gzip-compresses b without needing *testing.T, so it is safe to
// call from inside an HTTP handler goroutine. In-memory gzip never errors.
func gzipCompress(b []byte) []byte {
	var buf bytes.Buffer
	w := gzip.NewWriter(&buf)
	_, _ = w.Write(b)
	_ = w.Close()
	return buf.Bytes()
}

func acceptsGzip(h string) bool { return strings.Contains(strings.ToLower(h), "gzip") }

// capturedReq is a snapshot of one inbound HTTP request.
type capturedReq struct {
	Method         string
	Path           string
	RawQuery       string
	RequestURI     string
	Authorization  string
	AcceptEncoding string
	Accept         string
	ContentType    string
	UserAgent      string
	Body           []byte
}

// recordedRequest accumulates every request a fixture server received, so tests
// can assert on method, path, headers, and the POST body. Safe for -race.
type recordedRequest struct {
	mu   sync.Mutex
	reqs []capturedReq
}

func (r *recordedRequest) record(req *http.Request, body []byte) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.reqs = append(r.reqs, capturedReq{
		Method:         req.Method,
		Path:           req.URL.Path,
		RawQuery:       req.URL.RawQuery,
		RequestURI:     req.RequestURI,
		Authorization:  req.Header.Get("Authorization"),
		AcceptEncoding: req.Header.Get("Accept-Encoding"),
		Accept:         req.Header.Get("Accept"),
		ContentType:    req.Header.Get("Content-Type"),
		UserAgent:      req.Header.Get("User-Agent"),
		Body:           body,
	})
}

func (r *recordedRequest) Count() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return len(r.reqs)
}

func (r *recordedRequest) Last() capturedReq {
	r.mu.Lock()
	defer r.mu.Unlock()
	if len(r.reqs) == 0 {
		return capturedReq{}
	}
	return r.reqs[len(r.reqs)-1]
}

func (r *recordedRequest) All() []capturedReq {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := make([]capturedReq, len(r.reqs))
	copy(out, r.reqs)
	return out
}

// newFixtureServer returns a server that faithfully mimics the cs2.sh transport
// contract: it rejects any request lacking Accept-Encoding: gzip with a plain
// (uncompressed) 400, and otherwise serves body gzip-encoded with the
// Content-Encoding header set. It records every request for assertions.
func newFixtureServer(t *testing.T, body []byte) (*httptest.Server, *recordedRequest) {
	t.Helper()
	rec := &recordedRequest{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		reqBody, _ := io.ReadAll(r.Body)
		rec.record(r, reqBody)
		if !acceptsGzip(r.Header.Get("Accept-Encoding")) {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusBadRequest)
			_, _ = w.Write([]byte(`{"error":"validation_error","message":"gzip required","details":{"header":"Accept-Encoding","required":"gzip"}}`))
			return
		}
		w.Header().Set("Content-Encoding", "gzip")
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(gzipCompress(body))
	}))
	t.Cleanup(srv.Close)
	return srv, rec
}

// newErrorServer returns a server that always responds with status and a plain
// (never gzipped) JSON error body, matching the real API's error encoding.
func newErrorServer(t *testing.T, status int, errBody string) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_, _ = w.Write([]byte(errBody))
	}))
	t.Cleanup(srv.Close)
	return srv
}

// newTestClient wires a Client to srv with a dummy demo key and a sleeper that
// returns at once, so retry tests run fast. Extra options apply last.
func newTestClient(srv *httptest.Server, opts ...Option) *Client {
	base := []Option{
		WithBaseURL(srv.URL),
		WithAPIKey("demo_testkey"),
		WithHTTPClient(srv.Client()),
		withSleeper((&sleepRecorder{}).sleep),
	}
	return New(append(base, opts...)...)
}

// ptrOf returns a pointer to v; convenient for building nullable model fields.
func ptrOf[T any](v T) *T { return &v }

const floatEpsilon = 1e-9

func wantFloatPtr(t *testing.T, got *float64, want float64) {
	t.Helper()
	if got == nil {
		t.Fatalf("expected float %v, got nil pointer", want)
	}
	if math.Abs(*got-want) > floatEpsilon {
		t.Fatalf("expected float %v, got %v", want, *got)
	}
}

func wantNilFloatPtr(t *testing.T, got *float64) {
	t.Helper()
	if got != nil {
		t.Fatalf("expected nil float pointer, got %v", *got)
	}
}

func wantIntPtr(t *testing.T, got *int, want int) {
	t.Helper()
	if got == nil {
		t.Fatalf("expected int %d, got nil pointer", want)
	}
	if *got != want {
		t.Fatalf("expected int %d, got %d", want, *got)
	}
}

// fixtureJSON decodes a fixture into a generic map so tests can assert that a
// decoded struct field carries the same value as its JSON key. Asserting the
// mapping rather than a captured price keeps these tests valid across fixture
// recaptures, which otherwise break every hard-coded number at once.
func fixtureJSON(t *testing.T, name string) map[string]any {
	t.Helper()
	var raw map[string]any
	if err := json.Unmarshal(loadFixture(t, name), &raw); err != nil {
		t.Fatalf("unmarshal %s: %v", name, err)
	}
	return raw
}

// jsonPath walks dot-separated object keys and returns the leaf, or nil if any
// segment is missing. Keys containing dots are not supported.
func jsonPath(root any, path string) any {
	cur := root
	for _, key := range strings.Split(path, ".") {
		obj, ok := cur.(map[string]any)
		if !ok {
			return nil
		}
		cur, ok = obj[key]
		if !ok {
			return nil
		}
	}
	return cur
}

// wantFloatAt asserts got equals the number at path in the fixture.
func wantFloatAt(t *testing.T, got *float64, root any, path string) {
	t.Helper()
	want, ok := jsonPath(root, path).(float64)
	if !ok {
		t.Fatalf("fixture path %q is not a number", path)
	}
	wantFloatPtr(t, got, want)
}
