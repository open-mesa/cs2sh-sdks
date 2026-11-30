package cs2sh

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestNewDefaults(t *testing.T) {
	t.Setenv("CS2SH_API_KEY", "")
	c := New()
	if c.baseURL != DefaultBaseURL {
		t.Fatalf("default baseURL = %q, want %q", c.baseURL, DefaultBaseURL)
	}
	if c.maxRetries != 2 {
		t.Fatalf("default maxRetries = %d, want 2", c.maxRetries)
	}
	if c.timeout != 30*time.Second {
		t.Fatalf("default per-attempt timeout = %v, want 30s", c.timeout)
	}
	if c.maxRetryAfter != 60*time.Second {
		t.Fatalf("default maxRetryAfter = %v, want 60s", c.maxRetryAfter)
	}
	if c.userAgent != userAgentDefault {
		t.Fatalf("default userAgent = %q, want %q", c.userAgent, userAgentDefault)
	}
	if c.apiKey != "" {
		t.Fatalf("apiKey = %q, want empty with no option and no env", c.apiKey)
	}
	if c.httpClient == nil {
		t.Fatal("httpClient should be non-nil after New")
	}
	// Resource sub-structs must be wired so c.Prices.Latest etc. don't panic.
	if c.Prices == nil || c.Liquidity == nil || c.Archive == nil ||
		c.Market == nil || c.Market.Buff == nil || c.Market.Steam == nil {
		t.Fatal("New must wire all resource sub-structs")
	}
}

func TestNewReadsAPIKeyFromEnv(t *testing.T) {
	t.Setenv("CS2SH_API_KEY", "cs2_from_env")
	if got := New().apiKey; got != "cs2_from_env" {
		t.Fatalf("apiKey = %q, want the CS2SH_API_KEY value", got)
	}
	if got := New(WithAPIKey("cs2_explicit")).apiKey; got != "cs2_explicit" {
		t.Fatalf("apiKey = %q, want the explicit key over the env", got)
	}
}

func TestOptions(t *testing.T) {
	hc := &http.Client{Transport: http.DefaultTransport}
	c := New(
		WithAPIKey("cs2_abc"),
		WithBaseURL("https://example.test/"), // trailing slash must be trimmed
		WithHTTPClient(hc),
		WithMaxRetries(-5),              // negatives clamp to 0
		WithTimeout(-time.Second),       // negatives clamp to 0 (no bound)
		WithMaxRetryAfter(-time.Second), // negatives clamp to 0
		WithUserAgent("custom-agent/9"),
	)
	if c.apiKey != "cs2_abc" {
		t.Fatalf("apiKey = %q", c.apiKey)
	}
	if c.baseURL != "https://example.test" {
		t.Fatalf("baseURL = %q, want trailing slash trimmed", c.baseURL)
	}
	if c.maxRetries != 0 {
		t.Fatalf("maxRetries = %d, want clamped to 0", c.maxRetries)
	}
	if c.timeout != 0 {
		t.Fatalf("timeout = %v, want clamped to 0", c.timeout)
	}
	if c.maxRetryAfter != 0 {
		t.Fatalf("maxRetryAfter = %v, want clamped to 0", c.maxRetryAfter)
	}
	if c.userAgent != "custom-agent/9" {
		t.Fatalf("userAgent = %q", c.userAgent)
	}
	c = New(WithTimeout(5*time.Second), WithMaxRetryAfter(90*time.Second), WithMaxRetries(4))
	if c.timeout != 5*time.Second || c.maxRetryAfter != 90*time.Second || c.maxRetries != 4 {
		t.Fatalf("options not applied: timeout=%v maxRetryAfter=%v maxRetries=%d", c.timeout, c.maxRetryAfter, c.maxRetries)
	}
}

// The caller's *http.Client is used as given and never modified: the
// per-attempt timeout travels on the request context instead.
func TestWithHTTPClientUsedAsGiven(t *testing.T) {
	hc := &http.Client{Transport: http.DefaultTransport, Timeout: 3 * time.Second}
	c := New(WithHTTPClient(hc), WithTimeout(time.Second))
	if c.httpClient != hc {
		t.Fatal("caller's *http.Client must be used as given")
	}
	if hc.Timeout != 3*time.Second || hc.Transport != http.DefaultTransport {
		t.Fatalf("caller client mutated: Timeout=%v", hc.Timeout)
	}
	if New(WithHTTPClient(nil)).httpClient == nil {
		t.Fatal("WithHTTPClient(nil) must leave the default client in place")
	}
}

func TestDefaultClientShape(t *testing.T) {
	c := New()
	if c.httpClient.Timeout != 0 {
		t.Fatalf("default client Timeout = %v, want 0; the per-attempt timeout rides the request context", c.httpClient.Timeout)
	}
	tr, ok := c.httpClient.Transport.(*http.Transport)
	if !ok {
		t.Fatalf("default client Transport = %T, want *http.Transport", c.httpClient.Transport)
	}
	if tr == http.DefaultTransport {
		t.Fatal("default transport must be a clone, never a mutated http.DefaultTransport")
	}
}

func TestDoGzipHappyPath(t *testing.T) {
	srv, rec := newFixtureServer(t, loadFixture(t, "health.json"))
	c := newTestClient(srv)

	var resp HealthResponse
	if err := c.do(context.Background(), request{method: "GET", path: "/health", auth: false}, &resp); err != nil {
		t.Fatalf("do returned error: %v", err)
	}
	if resp.Status != HealthStatusUp {
		t.Fatalf("decoded status = %q, want up", resp.Status)
	}

	last := rec.Last()
	if !acceptsGzip(last.AcceptEncoding) {
		t.Fatalf("Accept-Encoding header = %q, must include gzip", last.AcceptEncoding)
	}
	if last.Accept != "application/json" {
		t.Fatalf("Accept header = %q, want application/json", last.Accept)
	}
	if last.UserAgent == "" {
		t.Fatal("User-Agent header must be set")
	}
	// auth:false means no Authorization header on /health.
	if last.Authorization != "" {
		t.Fatalf("Authorization should be empty for unauthenticated /health, got %q", last.Authorization)
	}
}

func TestDoSendsAuthorization(t *testing.T) {
	srv, rec := newFixtureServer(t, loadFixture(t, "latest-prices.json"))
	c := newTestClient(srv)

	var resp LatestPricesResponse
	if err := c.do(context.Background(), request{method: "GET", path: "/v1/prices/latest", auth: true}, &resp); err != nil {
		t.Fatalf("do returned error: %v", err)
	}
	if got := rec.Last().Authorization; got != "Bearer demo_testkey" {
		t.Fatalf("Authorization = %q, want %q", got, "Bearer demo_testkey")
	}
}

func TestDoIdentityDecode(t *testing.T) {
	// Server returns a plain (non-gzipped) 200 body. The transport must read it
	// as identity because Content-Encoding is absent.
	body := `{"status":"degraded","last_refreshed_at":"2026-01-01T00:00:00Z","sources":{},"stats":{"total_events":1,"market_hash_names":2,"variant_items":3}}`
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte(body))
	}))
	t.Cleanup(srv.Close)
	c := newTestClient(srv)

	var resp HealthResponse
	if err := c.do(context.Background(), request{method: "GET", path: "/health"}, &resp); err != nil {
		t.Fatalf("identity decode error: %v", err)
	}
	if resp.Status != HealthStatusDegraded {
		t.Fatalf("status = %q, want degraded", resp.Status)
	}
	if resp.Stats.TotalEvents != 1 || resp.Stats.VariantItems != 3 {
		t.Fatalf("stats parsed wrong: %+v", resp.Stats)
	}
}

func TestDoNoQueryString(t *testing.T) {
	srv, rec := newFixtureServer(t, loadFixture(t, "liquidity-items.json"))
	c := newTestClient(srv)

	var resp ItemLiquidityResponse
	if err := c.do(context.Background(), request{method: "GET", path: "/v1/liquidity/items", auth: true}, &resp); err != nil {
		t.Fatalf("do error: %v", err)
	}
	last := rec.Last()
	if last.RawQuery != "" {
		t.Fatalf("transport must never send a query string, got RawQuery=%q", last.RawQuery)
	}
	if strings.Contains(last.RequestURI, "?") {
		t.Fatalf("request URI must not contain '?', got %q", last.RequestURI)
	}
}

func TestDoRetryOn429ThenSuccess(t *testing.T) {
	gz := gzipBytes(t, loadFixture(t, "health.json"))
	var n int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if atomic.AddInt32(&n, 1) == 1 {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusTooManyRequests)
			_, _ = w.Write([]byte(`{"error":"rate_limited","message":"rate limited"}`))
			return
		}
		w.Header().Set("Content-Encoding", "gzip")
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(gz)
	}))
	t.Cleanup(srv.Close)
	c := newTestClient(srv)

	var resp HealthResponse
	if err := c.do(context.Background(), request{method: "GET", path: "/health"}, &resp); err != nil {
		t.Fatalf("expected retry to succeed, got error: %v", err)
	}
	if resp.Status != HealthStatusUp {
		t.Fatalf("status = %q after retry", resp.Status)
	}
	if got := atomic.LoadInt32(&n); got != 2 {
		t.Fatalf("expected exactly 2 attempts (429 then 200), got %d", got)
	}
}

func TestDoRetryExhaustReturnsAPIError(t *testing.T) {
	var n int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		atomic.AddInt32(&n, 1)
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusInternalServerError)
		_, _ = w.Write([]byte(`{"error":"internal_error","message":"boom"}`))
	}))
	t.Cleanup(srv.Close)
	c := newTestClient(srv) // default maxRetries = 2 -> 3 attempts total

	var resp HealthResponse
	err := c.do(context.Background(), request{method: "GET", path: "/health"}, &resp)
	if err == nil {
		t.Fatal("expected error after exhausting retries")
	}
	apiErr, ok := AsAPIError(err)
	if !ok {
		t.Fatalf("expected *APIError, got %T: %v", err, err)
	}
	if apiErr.Status != http.StatusInternalServerError {
		t.Fatalf("status = %d, want 500", apiErr.Status)
	}
	if got := atomic.LoadInt32(&n); got != 3 {
		t.Fatalf("expected 3 attempts (1 + 2 default retries), got %d", got)
	}
}

func TestDoMaxRetriesZeroSingleAttempt(t *testing.T) {
	var n int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		atomic.AddInt32(&n, 1)
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusInternalServerError)
		_, _ = w.Write([]byte(`{"error":"internal_error","message":"boom"}`))
	}))
	t.Cleanup(srv.Close)
	c := newTestClient(srv, WithMaxRetries(0))

	var resp HealthResponse
	err := c.do(context.Background(), request{method: "GET", path: "/health"}, &resp)
	if err == nil {
		t.Fatal("expected error")
	}
	if _, ok := AsAPIError(err); !ok {
		t.Fatalf("expected *APIError, got %T", err)
	}
	if got := atomic.LoadInt32(&n); got != 1 {
		t.Fatalf("maxRetries=0 must make exactly 1 attempt, got %d", got)
	}
}

func TestDo4xxNotRetried(t *testing.T) {
	// A 400 is not retryable; it should be returned after a single attempt.
	var n int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		atomic.AddInt32(&n, 1)
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusBadRequest)
		_, _ = w.Write([]byte(`{"error":"validation_error","message":"nope"}`))
	}))
	t.Cleanup(srv.Close)
	c := newTestClient(srv)

	err := c.do(context.Background(), request{method: "GET", path: "/v1/liquidity/items", auth: true}, nil)
	if !IsValidation(err) {
		t.Fatalf("expected validation error, got %v", err)
	}
	if got := atomic.LoadInt32(&n); got != 1 {
		t.Fatalf("4xx must not be retried, attempts=%d", got)
	}
}

func TestDoContextCancelled(t *testing.T) {
	srv, _ := newFixtureServer(t, loadFixture(t, "health.json"))
	c := newTestClient(srv)

	ctx, cancel := context.WithCancel(context.Background())
	cancel() // cancel before the call

	var resp HealthResponse
	err := c.do(ctx, request{method: "GET", path: "/health"}, &resp)
	if err == nil {
		t.Fatal("expected error from cancelled context")
	}
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("expected context.Canceled, got %v", err)
	}
}

// The backoff window is 0.5 s doubled per retry, capped at 8 s.
func TestBackoffLimit(t *testing.T) {
	want := []time.Duration{
		500 * time.Millisecond, time.Second, 2 * time.Second, 4 * time.Second,
		8 * time.Second, 8 * time.Second, 8 * time.Second,
	}
	for attempt, w := range want {
		if got := backoffLimit(attempt); got != w {
			t.Fatalf("backoffLimit(%d) = %v, want %v", attempt, got, w)
		}
	}
	for _, attempt := range []int{29, 30, 40, 63, 64, 1000} {
		if got := backoffLimit(attempt); got != 8*time.Second {
			t.Fatalf("backoffLimit(%d) = %v, want the 8s cap (no shift overflow)", attempt, got)
		}
	}
}

func TestFullJitterBounds(t *testing.T) {
	limit := 50 * time.Millisecond
	for i := 0; i < 1000; i++ {
		if got := fullJitter(limit); got < 0 || got > limit {
			t.Fatalf("fullJitter(%v) = %v, want within [0,%v]", limit, got, limit)
		}
	}
	if got := fullJitter(0); got != 0 {
		t.Fatalf("fullJitter(0) = %v, want 0", got)
	}
}

func TestSleepContext(t *testing.T) {
	start := time.Now()
	if err := sleepContext(context.Background(), time.Millisecond); err != nil {
		t.Fatalf("sleepContext returned %v", err)
	}
	if time.Since(start) > time.Second {
		t.Fatal("sleepContext slept far too long")
	}
	// Honors a cancelled context instead of sleeping out the full delay.
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if err := sleepContext(ctx, time.Hour); !errors.Is(err, context.Canceled) {
		t.Fatalf("sleepContext with cancelled ctx = %v, want context.Canceled", err)
	}
}

// The transport appends query parameters to GETs, encoded once with keys in
// sorted order, so the URL is deterministic.
func TestDoEncodesQuery(t *testing.T) {
	srv, rec := newFixtureServer(t, loadFixture(t, "health.json"))
	c := newTestClient(srv)

	q := url.Values{}
	q.Set("sources", "buff,steam")
	q.Set("currency", "EUR")
	if err := c.do(context.Background(), request{method: "GET", path: "/v1/prices/latest", query: q, auth: true}, nil); err != nil {
		t.Fatalf("do error: %v", err)
	}
	last := rec.Last()
	if last.Path != "/v1/prices/latest" {
		t.Fatalf("path = %q", last.Path)
	}
	if last.RawQuery != "currency=EUR&sources=buff%2Csteam" {
		t.Fatalf("RawQuery = %q, want currency=EUR&sources=buff%%2Csteam", last.RawQuery)
	}
}

// Every GET method returns a nil response alongside an error, so a non-nil
// response always carries data. Before this, the GET methods returned a pointer
// to an empty response with the error.
func TestGetMethodsReturnNilOnError(t *testing.T) {
	srv := newErrorServer(t, http.StatusForbidden, `{"error":"forbidden","message":"plan"}`)
	c := newTestClient(srv)
	ctx := context.Background()

	cases := map[string]func() (bool, error){
		"Prices.LatestAll": func() (bool, error) {
			r, err := c.Prices.LatestAll(ctx, LatestAllParams{})
			return r == nil, err
		},
		"Market.Buff.Latest": func() (bool, error) {
			r, err := c.Market.Buff.Latest(ctx, MarketLatestParams{})
			return r == nil, err
		},
		"Market.Steam.Latest": func() (bool, error) {
			r, err := c.Market.Steam.Latest(ctx, MarketLatestParams{})
			return r == nil, err
		},
		"Market.CSFloat.Latest": func() (bool, error) {
			r, err := c.Market.CSFloat.Latest(ctx, MarketLatestParams{})
			return r == nil, err
		},
		"Liquidity.Items": func() (bool, error) {
			r, err := c.Liquidity.Items(ctx)
			return r == nil, err
		},
		"Schema": func() (bool, error) {
			r, err := c.Schema(ctx)
			return r == nil, err
		},
		"FX": func() (bool, error) {
			r, err := c.FX(ctx)
			return r == nil, err
		},
		"Health": func() (bool, error) {
			r, err := c.Health(ctx)
			return r == nil, err
		},
	}
	for name, call := range cases {
		isNil, err := call()
		if !IsForbidden(err) {
			t.Errorf("%s: err = %v, want 403", name, err)
		}
		if !isNil {
			t.Errorf("%s: response must be nil alongside an error", name)
		}
	}
}
