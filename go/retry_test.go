package cs2sh

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strconv"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// healthOK writes a gzipped /health 200, the success reply of the retry tests.
func healthOK(w http.ResponseWriter, body []byte) {
	w.Header().Set("Content-Encoding", "gzip")
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(body)
}

// failThenOK replies with status (and the given headers) to the first fails
// requests and with a /health 200 afterwards. It counts every request.
func failThenOK(t *testing.T, fails int, status int, header http.Header) (*httptest.Server, *int32) {
	t.Helper()
	ok := gzipCompress(loadFixture(t, "health.json"))
	var n int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if int(atomic.AddInt32(&n, 1)) <= fails {
			for k, vs := range header {
				w.Header()[k] = vs
			}
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(status)
			_, _ = fmt.Fprintf(w, `{"error":"code_%d","message":"x"}`, status)
			return
		}
		healthOK(w, ok)
	}))
	t.Cleanup(srv.Close)
	return srv, &n
}

// hijackWrite writes raw bytes straight onto the connection and closes it,
// for responses net/http would refuse to produce (cut-off bodies, no reply).
func hijackWrite(t *testing.T, w http.ResponseWriter, raw []byte) {
	hj, ok := w.(http.Hijacker)
	if !ok {
		t.Error("response writer cannot hijack")
		return
	}
	conn, buf, err := hj.Hijack()
	if err != nil {
		t.Errorf("hijack: %v", err)
		return
	}
	_, _ = buf.Write(raw)
	_ = buf.Flush()
	_ = conn.Close()
}

func TestRetryableStatuses(t *testing.T) {
	for _, status := range []int{408, 429, 500, 502, 503, 504} {
		t.Run(strconv.Itoa(status), func(t *testing.T) {
			srv, n := failThenOK(t, 1, status, nil)
			resp, err := newTestClient(srv).Health(context.Background())
			if err != nil {
				t.Fatalf("status %d must be retried, got %v", status, err)
			}
			if resp.Status != HealthStatusUp || atomic.LoadInt32(n) != 2 {
				t.Fatalf("attempts = %d, want 2 (one %d, then 200)", atomic.LoadInt32(n), status)
			}
		})
	}
}

func TestNonRetryableStatuses(t *testing.T) {
	for _, status := range []int{400, 401, 403, 404, 405, 409, 422, 501, 505} {
		t.Run(strconv.Itoa(status), func(t *testing.T) {
			srv, n := failThenOK(t, 1, status, nil)
			_, err := newTestClient(srv).Health(context.Background())
			apiErr, ok := AsAPIError(err)
			if !ok || apiErr.Status != status {
				t.Fatalf("want the %d APIError, got %v", status, err)
			}
			if got := atomic.LoadInt32(n); got != 1 {
				t.Fatalf("status %d must not be retried, attempts = %d", status, got)
			}
		})
	}
}

// A connection dropped before any response is a network error: retried, and
// once retries run out it surfaces as a TransportError of kind network.
func TestRetryOnNetworkError(t *testing.T) {
	ok := gzipCompress(loadFixture(t, "health.json"))
	var n int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if atomic.AddInt32(&n, 1) == 1 {
			hijackWrite(t, w, nil) // close without replying
			return
		}
		healthOK(w, ok)
	}))
	t.Cleanup(srv.Close)

	if _, err := newTestClient(srv).Health(context.Background()); err != nil {
		t.Fatalf("network error must be retried, got %v", err)
	}
	if got := atomic.LoadInt32(&n); got != 2 {
		t.Fatalf("attempts = %d, want 2", got)
	}

	drop := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hijackWrite(t, w, nil)
	}))
	t.Cleanup(drop.Close)
	_, err := newTestClient(drop, WithMaxRetries(0)).Health(context.Background())
	te, isTE := AsTransportError(err)
	if !isTE || te.Kind != TransportNetwork || te.Method != "GET" || te.Path != "/health" || te.Status != 0 {
		t.Fatalf("want a network TransportError for GET /health, got %#v", err)
	}
}

func TestRetryAfterDeltaSecondsHonored(t *testing.T) {
	srv, n := failThenOK(t, 1, 503, http.Header{"Retry-After": {"3"}})
	rec := &sleepRecorder{}
	c := newTestClient(srv, withSleeper(rec.sleep), withJitter(maxJitter))
	if _, err := c.Health(context.Background()); err != nil {
		t.Fatalf("Health: %v", err)
	}
	if got := rec.Delays(); !reflect.DeepEqual(got, []time.Duration{3 * time.Second}) {
		t.Fatalf("waits = %v, want exactly the Retry-After [3s]", got)
	}
	if atomic.LoadInt32(n) != 2 {
		t.Fatalf("attempts = %d, want 2", atomic.LoadInt32(n))
	}
}

func TestRetryAfterHTTPDateHonored(t *testing.T) {
	now := time.Date(2026, 11, 30, 12, 0, 0, 0, time.UTC)
	date := now.Add(4 * time.Second).Format(http.TimeFormat)
	srv, _ := failThenOK(t, 1, 429, http.Header{"Retry-After": {date}})
	rec := &sleepRecorder{}
	c := newTestClient(srv, withSleeper(rec.sleep), withClock(func() time.Time { return now }), withJitter(maxJitter))
	if _, err := c.Health(context.Background()); err != nil {
		t.Fatalf("Health: %v", err)
	}
	if got := rec.Delays(); !reflect.DeepEqual(got, []time.Duration{4 * time.Second}) {
		t.Fatalf("waits = %v, want [4s] from the HTTP-date", got)
	}
}

func TestRetryAfterZeroRetriesAtOnce(t *testing.T) {
	srv, _ := failThenOK(t, 1, 503, http.Header{"Retry-After": {"0"}})
	rec := &sleepRecorder{}
	c := newTestClient(srv, withSleeper(rec.sleep), withJitter(maxJitter))
	if _, err := c.Health(context.Background()); err != nil {
		t.Fatalf("Health: %v", err)
	}
	if got := rec.Delays(); !reflect.DeepEqual(got, []time.Duration{0}) {
		t.Fatalf("waits = %v, want [0]: a zero Retry-After is not replaced by backoff", got)
	}
}

func TestRetryAfterAboveCapNotWaited(t *testing.T) {
	srv, n := failThenOK(t, 5, 429, http.Header{"Retry-After": {"61"}})
	rec := &sleepRecorder{}
	_, err := newTestClient(srv, withSleeper(rec.sleep)).Health(context.Background())
	apiErr, ok := AsAPIError(err)
	if !ok || !IsRateLimited(err) {
		t.Fatalf("want the 429 APIError, got %v", err)
	}
	if apiErr.RetryAfter == nil || *apiErr.RetryAfter != 61*time.Second {
		t.Fatalf("RetryAfter = %v, want 61s", apiErr.RetryAfter)
	}
	if got := atomic.LoadInt32(n); got != 1 {
		t.Fatalf("attempts = %d, want 1: a Retry-After above the cap is not waited out", got)
	}
	if got := rec.Delays(); len(got) != 0 {
		t.Fatalf("waits = %v, want none", got)
	}
}

func TestRetryAfterAtCapAndRaisedCapWaited(t *testing.T) {
	// Exactly the default 60 s cap is not "above" it.
	srv, n := failThenOK(t, 1, 429, http.Header{"Retry-After": {"60"}})
	rec := &sleepRecorder{}
	if _, err := newTestClient(srv, withSleeper(rec.sleep)).Health(context.Background()); err != nil {
		t.Fatalf("Retry-After at the cap must be waited, got %v", err)
	}
	if got := rec.Delays(); !reflect.DeepEqual(got, []time.Duration{60 * time.Second}) || atomic.LoadInt32(n) != 2 {
		t.Fatalf("waits = %v attempts = %d, want [60s] and 2", got, atomic.LoadInt32(n))
	}

	// WithMaxRetryAfter raises the cap.
	srv, n = failThenOK(t, 1, 503, http.Header{"Retry-After": {"120"}})
	rec = &sleepRecorder{}
	c := newTestClient(srv, withSleeper(rec.sleep), WithMaxRetryAfter(2*time.Minute))
	if _, err := c.Health(context.Background()); err != nil {
		t.Fatalf("raised cap: %v", err)
	}
	if got := rec.Delays(); !reflect.DeepEqual(got, []time.Duration{120 * time.Second}) || atomic.LoadInt32(n) != 2 {
		t.Fatalf("waits = %v attempts = %d, want [120s] and 2", got, atomic.LoadInt32(n))
	}

	// And WithMaxRetryAfter lowers it.
	srv, n = failThenOK(t, 1, 503, http.Header{"Retry-After": {"5"}})
	_, err := newTestClient(srv, WithMaxRetryAfter(time.Second)).Health(context.Background())
	if apiErr, ok := AsAPIError(err); !ok || apiErr.RetryAfter == nil || *apiErr.RetryAfter != 5*time.Second || atomic.LoadInt32(n) != 1 {
		t.Fatalf("lowered cap: err=%v attempts=%d, want the 503 at once with RetryAfter 5s", err, atomic.LoadInt32(n))
	}
}

// Without Retry-After, each retry draws from a full-jitter window of 0.5 s
// doubled per retry, capped at 8 s.
func TestBackoffWithoutRetryAfter(t *testing.T) {
	srv, n := failThenOK(t, 100, 500, nil)
	rec := &sleepRecorder{}
	var mu sync.Mutex
	var limits []time.Duration
	jitter := func(limit time.Duration) time.Duration {
		mu.Lock()
		limits = append(limits, limit)
		mu.Unlock()
		return limit / 2
	}
	c := newTestClient(srv, withSleeper(rec.sleep), withJitter(jitter), WithMaxRetries(6))
	if _, err := c.Health(context.Background()); !IsServerError(err) {
		t.Fatalf("want the 500 after retries, got %v", err)
	}
	wantLimits := []time.Duration{
		500 * time.Millisecond, time.Second, 2 * time.Second, 4 * time.Second, 8 * time.Second, 8 * time.Second,
	}
	if !reflect.DeepEqual(limits, wantLimits) {
		t.Fatalf("jitter windows = %v, want %v", limits, wantLimits)
	}
	wantWaits := make([]time.Duration, len(wantLimits))
	for i, l := range wantLimits {
		wantWaits[i] = l / 2
	}
	if got := rec.Delays(); !reflect.DeepEqual(got, wantWaits) {
		t.Fatalf("waits = %v, want the jitter draws %v", got, wantWaits)
	}
	if got := atomic.LoadInt32(n); got != 7 {
		t.Fatalf("attempts = %d, want 7", got)
	}
}

// A caller context cancelled while waiting between retries ends the call with
// the context's error.
func TestRetryWaitHonorsCallerContext(t *testing.T) {
	srv, n := failThenOK(t, 5, 503, nil)
	ctx, cancel := context.WithCancel(context.Background())
	sleeper := func(context.Context, time.Duration) error {
		cancel()
		return ctx.Err()
	}
	_, err := newTestClient(srv, withSleeper(sleeper)).Health(ctx)
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("want context.Canceled, got %v", err)
	}
	if got := atomic.LoadInt32(n); got != 1 {
		t.Fatalf("attempts = %d, want 1", got)
	}
}

// A body cut off after the JSON value was decoded is a network failure that
// gets retried; the retry must not inherit what the failed attempt decoded.
func TestRetryDiscardsPartialDecode(t *testing.T) {
	stale := gzipCompress([]byte(`{"response_time":"t1","currency":"USD","items":{"stale-item":{}},"errors":[]}`))
	fresh := gzipCompress([]byte(`{"response_time":"t2","currency":"USD","items":{"fresh-item":{}}}`))
	var n int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if atomic.AddInt32(&n, 1) == 1 {
			// Declare the full length, then cut the gzip trailer off.
			head := fmt.Sprintf("HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n", len(stale))
			hijackWrite(t, w, append([]byte(head), stale[:len(stale)-8]...))
			return
		}
		healthOK(w, fresh)
	}))
	t.Cleanup(srv.Close)

	resp, err := newTestClient(srv).Prices.LatestAll(context.Background(), LatestAllParams{})
	if err != nil {
		t.Fatalf("cut-off body must be retried, got %v", err)
	}
	if atomic.LoadInt32(&n) != 2 {
		t.Fatalf("attempts = %d, want 2", atomic.LoadInt32(&n))
	}
	if _, ok := resp.Items["stale-item"]; ok || len(resp.Items) != 1 || resp.ResponseTime != "t2" {
		t.Fatalf("result carries the failed attempt's data: %+v", resp)
	}
	if resp.Errors != nil {
		t.Fatalf("Errors = %#v, want nil as in the successful body", resp.Errors)
	}

	// With no retries left the same failure is a network TransportError.
	atomic.StoreInt32(&n, 0)
	_, err = newTestClient(srv, WithMaxRetries(0)).Prices.LatestAll(context.Background(), LatestAllParams{})
	if te, ok := AsTransportError(err); !ok || te.Kind != TransportNetwork || te.Status != 200 {
		t.Fatalf("want a network TransportError with status 200, got %#v", err)
	}
}

// stallServer stalls the first stalls requests (until the client gives up)
// and serves a /health 200 afterwards. With bodyFirst it sends the headers and
// part of the body before stalling.
func stallServer(t *testing.T, stalls int, bodyFirst bool) (*httptest.Server, *int32) {
	t.Helper()
	ok := gzipCompress(loadFixture(t, "health.json"))
	var n int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if int(atomic.AddInt32(&n, 1)) <= stalls {
			if bodyFirst {
				w.Header().Set("Content-Encoding", "gzip")
				w.Header().Set("X-Request-ID", "stalled")
				w.WriteHeader(http.StatusOK)
				_, _ = w.Write(ok[:len(ok)/2])
				w.(http.Flusher).Flush()
			}
			select {
			case <-r.Context().Done():
			case <-time.After(5 * time.Second):
			}
			return
		}
		healthOK(w, ok)
	}))
	t.Cleanup(srv.Close)
	return srv, &n
}

func TestPerAttemptTimeoutRetried(t *testing.T) {
	srv, n := stallServer(t, 1, false)
	start := time.Now()
	resp, err := newTestClient(srv, WithTimeout(50*time.Millisecond)).Health(context.Background())
	if err != nil {
		t.Fatalf("a timed-out attempt must be retried, got %v", err)
	}
	if resp.Status != HealthStatusUp || atomic.LoadInt32(n) != 2 {
		t.Fatalf("attempts = %d, want 2", atomic.LoadInt32(n))
	}
	if time.Since(start) > 3*time.Second {
		t.Fatalf("the per-attempt timeout did not cut the stalled attempt short (%v)", time.Since(start))
	}
}

func TestPerAttemptTimeoutError(t *testing.T) {
	for _, bodyFirst := range []bool{false, true} {
		t.Run(fmt.Sprintf("bodyFirst=%v", bodyFirst), func(t *testing.T) {
			srv, n := stallServer(t, 10, bodyFirst)
			start := time.Now()
			_, err := newTestClient(srv, WithTimeout(50*time.Millisecond), WithMaxRetries(0)).Health(context.Background())
			te, ok := AsTransportError(err)
			if !ok || te.Kind != TransportTimeout || !te.Timeout() {
				t.Fatalf("want a timeout TransportError, got %#v", err)
			}
			if !errors.Is(err, context.DeadlineExceeded) {
				t.Fatalf("a timeout must unwrap to context.DeadlineExceeded: %v", err)
			}
			if bodyFirst && (te.Status != 200 || te.RequestID != "stalled") {
				t.Fatalf("a timeout mid-body keeps the response status and id, got %+v", te)
			}
			if time.Since(start) > 3*time.Second || atomic.LoadInt32(n) != 1 {
				t.Fatalf("elapsed %v attempts %d, want a prompt single attempt", time.Since(start), atomic.LoadInt32(n))
			}
		})
	}
}

// The caller's own deadline or cancellation is returned as the context's
// error, never as a TransportError, and is not retried. The no-retry client
// shows the error the attempt itself produces, before any retry wait could
// replace it with ctx.Err().
func TestCallerDeadlineNotRetried(t *testing.T) {
	for _, retries := range []int{2, 0} {
		t.Run(fmt.Sprintf("retries=%d", retries), func(t *testing.T) {
			srv, n := stallServer(t, 10, false)
			ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
			defer cancel()
			c := newTestClient(srv, WithTimeout(10*time.Second), WithMaxRetries(retries))
			_, err := c.Health(ctx)
			if !errors.Is(err, context.DeadlineExceeded) {
				t.Fatalf("want context.DeadlineExceeded, got %v", err)
			}
			if IsTransport(err) {
				t.Fatalf("the caller's deadline must not be a TransportError: %#v", err)
			}
			if got := atomic.LoadInt32(n); got != 1 {
				t.Fatalf("attempts = %d, want 1", got)
			}

			cctx, ccancel := context.WithCancel(context.Background())
			ccancel()
			_, err = c.Health(cctx)
			if !errors.Is(err, context.Canceled) || IsTransport(err) {
				t.Fatalf("cancelled call: want bare context.Canceled, got %#v", err)
			}
		})
	}
}

func TestBadGzipIsTransportError(t *testing.T) {
	good := gzipCompress(loadFixture(t, "health.json"))
	badCRC := append([]byte(nil), good...)
	badCRC[len(badCRC)-8] ^= 0xff // corrupt the CRC-32 in the trailer
	bodies := map[string][]byte{
		"not gzip": []byte("this is not gzip"),
		"bad crc":  badCRC,
	}
	for name, body := range bodies {
		t.Run(name, func(t *testing.T) {
			var n int32
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				atomic.AddInt32(&n, 1)
				w.Header().Set("X-Request-ID", "gz-1")
				healthOK(w, body)
			}))
			t.Cleanup(srv.Close)
			_, err := newTestClient(srv).Health(context.Background())
			te, ok := AsTransportError(err)
			if !ok || te.Kind != TransportGzip {
				t.Fatalf("want a gzip TransportError, got %#v", err)
			}
			if te.Status != 200 || te.RequestID != "gz-1" {
				t.Fatalf("Status/RequestID = %d/%q, want 200/gz-1", te.Status, te.RequestID)
			}
			if got := atomic.LoadInt32(&n); got != 1 {
				t.Fatalf("a bad gzip body must not be retried, attempts = %d", got)
			}
		})
	}
}

func TestNonJSON2xxIsTransportError(t *testing.T) {
	cases := map[string]struct {
		body []byte
		gzip bool
	}{
		"html identity": {[]byte("<html>maintenance</html>"), false},
		"html gzipped":  {gzipCompress([]byte("<html>maintenance</html>")), true},
		"empty":         {nil, false},
		"wrong shape":   {[]byte(`{"status":7}`), false},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			var n int32
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				atomic.AddInt32(&n, 1)
				if tc.gzip {
					w.Header().Set("Content-Encoding", "gzip")
				}
				w.WriteHeader(http.StatusOK)
				_, _ = w.Write(tc.body)
			}))
			t.Cleanup(srv.Close)
			resp, err := newTestClient(srv).Health(context.Background())
			te, ok := AsTransportError(err)
			if !ok || te.Kind != TransportDecode || te.Status != 200 {
				t.Fatalf("want a decode TransportError with status 200, got %#v", err)
			}
			if resp != nil {
				t.Fatalf("response must be nil on a decode failure")
			}
			if got := atomic.LoadInt32(&n); got != 1 {
				t.Fatalf("a non-JSON 2xx must not be retried, attempts = %d", got)
			}
		})
	}
	// The JSON error stays reachable through errors.As.
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte("<html>"))
	}))
	t.Cleanup(srv.Close)
	_, err := newTestClient(srv).Health(context.Background())
	var syntaxErr *json.SyntaxError
	if !errors.As(err, &syntaxErr) {
		t.Fatalf("errors.As(*json.SyntaxError) failed on %#v", err)
	}
}
