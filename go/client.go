package cs2sh

import (
	"bytes"
	"compress/gzip"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/rand"
	"net/http"
	"net/url"
	"os"
	"reflect"
	"strconv"
	"strings"
	"sync"
	"time"
)

const userAgentDefault = "cs2sh-go/0.1.1"

// Client is safe for concurrent use. Construct with [New].
type Client struct {
	baseURL         string
	apiKey          string
	httpClient      *http.Client
	maxRetries      int
	timeout         time.Duration // per attempt; 0 = none
	maxRetryAfter   time.Duration
	userAgent       string
	minSendInterval time.Duration // 0 = no request pacing

	// Retry seams. New sets the real implementations; in-package tests
	// replace them (see hooks_test.go) to record delays without waiting.
	sleep  func(ctx context.Context, d time.Duration) error
	now    func() time.Time                        // clock for HTTP-date Retry-After
	jitter func(limit time.Duration) time.Duration // uniform in [0, limit]

	paceMu   sync.Mutex
	nextSend time.Time // earliest allowed next physical send when pacing

	// Endpoint namespaces, built by the generated initResources. Top-level
	// operations (Account, Schema, FX, Health) are methods on Client itself.

	// Prices holds the /v1/prices endpoints.
	Prices *PricesResource
	// Market holds the per-marketplace book endpoints under /v1/market.
	Market *MarketResource
	// Archive holds the /v1/archive endpoints.
	Archive *ArchiveResource
	// Liquidity holds the /v1/liquidity endpoints.
	Liquidity *LiquidityResource
	// Sales holds the /v1/sales endpoints, with page and row iterators.
	Sales *SalesResource
	// Live holds the /v1/live endpoints: capabilities, one namespace per
	// market, and Follow.
	Live *LiveResource
}

// New constructs a Client. Defaults: the key from CS2SH_API_KEY when
// [WithAPIKey] is not given (an operation that needs a key and has none fails
// with [ErrNoAPIKey] before any I/O), 2 retries, a 30 s per-attempt timeout, and a 60 s
// cap on honored Retry-After values.
func New(opts ...Option) *Client {
	c := &Client{
		baseURL:       DefaultBaseURL,
		maxRetries:    defaultMaxRetries,
		timeout:       defaultTimeout,
		maxRetryAfter: defaultMaxRetryAfter,
		userAgent:     userAgentDefault,
		sleep:         sleepContext,
		now:           time.Now,
		jitter:        fullJitter,
	}
	for _, o := range opts {
		o(c)
	}
	if c.apiKey == "" {
		c.apiKey = os.Getenv(apiKeyEnv)
	}
	if c.httpClient == nil {
		c.httpClient = &http.Client{Transport: defaultTransport()}
	}
	c.baseURL = strings.TrimRight(c.baseURL, "/")
	c.initResources()
	return c
}

func defaultTransport() *http.Transport {
	return http.DefaultTransport.(*http.Transport).Clone()
}

// request is one API call as the operation helpers describe it. do is the
// only code that turns it into net/http traffic.
type request struct {
	method string     // "GET" or "POST"
	path   string     // begins with "/", e.g. "/v1/prices/latest"; never carries a query
	query  url.Values // GET query parameters; nil or empty sends none
	body   []byte     // the JSON body of a POST; nil for GET
	auth   bool       // true => send Authorization: Bearer <apiKey>
}

// do sends req, retrying retryable failures, and decodes a 2xx body into out
// (a pointer, or nil to discard the body). When out embeds respMeta it also
// receives the response's [ResponseMeta].
//
// It returns nil, [ErrNoAPIKey] before any I/O when req needs a key and the
// client has none, an [*APIError] for status >= 400, a [*TransportError], or
// the caller's context error when ctx ends first.
func (c *Client) do(ctx context.Context, req request, out any) error {
	if req.auth && c.apiKey == "" {
		return ErrNoAPIKey
	}
	reqURL := c.baseURL + req.path
	if len(req.query) > 0 {
		// Encode sorts by key, so the URL is deterministic.
		reqURL += "?" + req.query.Encode()
	}

	for attempt := 0; ; attempt++ {
		if attempt > 0 {
			// A retried attempt must not inherit fields a failed one decoded
			// before its body was cut off.
			resetOut(out)
		}
		if err := c.pace(ctx); err != nil {
			return err
		}
		err := c.attempt(ctx, req, reqURL, out)
		if err == nil || attempt >= c.maxRetries || !retryable(err) {
			return err
		}
		delay, ok := c.retryDelay(err, attempt)
		if !ok {
			return err
		}
		if serr := c.sleep(ctx, delay); serr != nil {
			return serr
		}
	}
}

// attempt performs one HTTP exchange under the per-attempt timeout.
func (c *Client) attempt(ctx context.Context, req request, reqURL string, out any) error {
	actx := ctx
	if c.timeout > 0 {
		var cancel context.CancelFunc
		actx, cancel = context.WithTimeout(ctx, c.timeout)
		defer cancel()
	}

	var reader io.Reader
	if req.body != nil {
		reader = bytes.NewReader(req.body)
	}
	httpReq, err := http.NewRequestWithContext(actx, req.method, reqURL, reader)
	if err != nil {
		return fmt.Errorf("cs2sh: build request: %w", err)
	}
	httpReq.Header.Set("Accept-Encoding", acceptEncoding)
	httpReq.Header.Set("Accept", "application/json")
	httpReq.Header.Set("User-Agent", c.userAgent)
	if req.body != nil {
		httpReq.Header.Set("Content-Type", "application/json")
	}
	if req.auth {
		httpReq.Header.Set(authHeader, authScheme+" "+c.apiKey)
	}

	resp, err := c.httpClient.Do(httpReq)
	if err != nil {
		return transportFailure(ctx, actx, req, TransportNetwork, nil, err)
	}
	defer resp.Body.Close()

	if resp.StatusCode >= 400 {
		data, _ := readBody(resp)
		return newAPIError(resp.StatusCode, resp.Header, data, c.now())
	}

	kind, err := decodeBody(resp, out)
	if err != nil {
		return transportFailure(ctx, actx, req, kind, resp, err)
	}
	if m, ok := out.(metaCarrier); ok {
		m.setMeta(newResponseMeta(resp.StatusCode, resp.Header))
	}
	return nil
}

// transportFailure builds the error for a failed exchange. The caller's own
// cancellation or deadline wins and is returned as ctx.Err(); the per-attempt
// timeout expiring becomes a TransportTimeout whatever stage it interrupted.
func transportFailure(ctx, actx context.Context, req request, kind TransportErrorKind, resp *http.Response, err error) error {
	if ctxErr := ctx.Err(); ctxErr != nil {
		return ctxErr
	}
	if errors.Is(actx.Err(), context.DeadlineExceeded) {
		kind = TransportTimeout
	}
	te := &TransportError{Kind: kind, Method: req.method, Path: req.path, Err: err}
	if resp != nil {
		te.Status = resp.StatusCode
		te.RequestID = resp.Header.Get(headerRequestID)
	}
	return te
}

// retryable reports whether a failed attempt may be retried: network
// failures, the per-attempt timeout, and the statuses in retryStatuses. Every
// endpoint is a read and every POST body is idempotent, so this holds for all
// of them. A 2xx body that fails to decompress or decode is not retried.
func retryable(err error) bool {
	var apiErr *APIError
	if errors.As(err, &apiErr) {
		return retryStatuses[apiErr.Status]
	}
	var tErr *TransportError
	if errors.As(err, &tErr) {
		return tErr.Kind == TransportNetwork || tErr.Kind == TransportTimeout
	}
	return false
}

// retryDelay returns how long to wait before retrying after the attempt-th
// failure. A server Retry-After is honored (in whole seconds); above the
// client's cap it is not waited out and ok is false, so the error is returned
// with RetryAfter set. Otherwise the delay is full-jitter exponential backoff.
func (c *Client) retryDelay(err error, attempt int) (delay time.Duration, ok bool) {
	if apiErr, isAPI := AsAPIError(err); isAPI && apiErr.RetryAfter != nil {
		if *apiErr.RetryAfter > c.maxRetryAfter {
			return 0, false
		}
		return *apiErr.RetryAfter, true
	}
	return c.jitter(backoffLimit(attempt)), true
}

// backoffLimit is the upper bound of the full-jitter window after the
// attempt-th failure (0-based): retryBaseDelay doubled per attempt, capped at
// retryMaxDelay.
func backoffLimit(attempt int) time.Duration {
	if attempt >= 30 {
		return retryMaxDelay
	}
	d := retryBaseDelay << uint(attempt)
	if d <= 0 || d > retryMaxDelay {
		return retryMaxDelay
	}
	return d
}

// fullJitter returns a uniform random duration in [0, limit].
func fullJitter(limit time.Duration) time.Duration {
	if limit <= 0 {
		return 0
	}
	return time.Duration(rand.Int63n(int64(limit) + 1))
}

// sleepContext waits d or until ctx ends, returning ctx.Err() in that case.
func sleepContext(ctx context.Context, d time.Duration) error {
	if d <= 0 {
		return ctx.Err()
	}
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-timer.C:
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

// parseRetryAfter reads a Retry-After value in whole seconds: delta-seconds
// (ASCII digits only), or an HTTP-date minus now rounded up, with a date in
// the past giving 0. ok is false when the header is absent or anything else,
// a decimal included, in which case the caller falls back to backoff.
func parseRetryAfter(v string, now time.Time) (time.Duration, bool) {
	v = strings.TrimSpace(v)
	if v == "" {
		return 0, false
	}
	if isDigits(v) {
		secs, err := strconv.ParseInt(v, 10, 64)
		if err != nil || secs > 1e9 { // ~31 years; keeps the Duration from overflowing
			secs = 1e9
		}
		return time.Duration(secs) * time.Second, true
	}
	if t, err := http.ParseTime(v); err == nil {
		d := t.Sub(now)
		if d <= 0 {
			return 0, true
		}
		secs := (d + time.Second - 1) / time.Second
		return secs * time.Second, true
	}
	return 0, false
}

func isDigits(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] < '0' || s[i] > '9' {
			return false
		}
	}
	return s != ""
}

// resetOut zeroes the value out points to, if any.
func resetOut(out any) {
	if out == nil {
		return
	}
	if v := reflect.ValueOf(out); v.Kind() == reflect.Pointer && !v.IsNil() {
		v.Elem().SetZero()
	}
}

// pace applies the optional min-send interval.
func (c *Client) pace(ctx context.Context) error {
	if c.minSendInterval <= 0 {
		return nil
	}
	c.paceMu.Lock()
	now := time.Now()
	slot := c.nextSend
	if slot.Before(now) {
		slot = now
	}
	c.nextSend = slot.Add(c.minSendInterval)
	c.paceMu.Unlock()

	return sleepContext(ctx, time.Until(slot))
}

// readTracker records the first non-EOF error the raw body returns, which
// separates a connection failure from a malformed body when the gzip or JSON
// layer above reports it.
type readTracker struct {
	r   io.Reader
	err error
}

func (t *readTracker) Read(p []byte) (int, error) {
	n, err := t.r.Read(p)
	if err != nil && err != io.EOF && t.err == nil {
		t.err = err
	}
	return n, err
}

// gzipErr tags an error the gzip layer reported.
type gzipErr struct{ err error }

func (e gzipErr) Error() string { return e.err.Error() }
func (e gzipErr) Unwrap() error { return e.err }

// gzipTagReader tags every non-EOF error from the gzip reader.
type gzipTagReader struct{ r *gzip.Reader }

func (g gzipTagReader) Read(p []byte) (int, error) {
	n, err := g.r.Read(p)
	if err != nil && err != io.EOF {
		err = gzipErr{err}
	}
	return n, err
}

// decodeBody decodes a 2xx body into out (or discards it when out is nil),
// decompressing it when it is labelled gzip. The body is read to its end, so
// the gzip checksum is verified and the connection can be reused. A failure is
// classified: the raw body failing is network, the gzip layer failing is gzip,
// anything else (not JSON, wrong shape, empty) is decode.
func decodeBody(resp *http.Response, out any) (TransportErrorKind, error) {
	raw := &readTracker{r: resp.Body}
	var r io.Reader = raw
	if strings.EqualFold(resp.Header.Get("Content-Encoding"), "gzip") {
		gr, err := gzip.NewReader(raw)
		if err != nil {
			if raw.err != nil {
				return TransportNetwork, raw.err
			}
			return TransportGzip, err
		}
		defer gr.Close()
		r = gzipTagReader{gr}
	}

	var err error
	if out != nil {
		err = json.NewDecoder(r).Decode(out)
	}
	if err == nil {
		_, err = io.Copy(io.Discard, r)
	}
	if err == nil {
		return "", nil
	}
	var gz gzipErr
	switch {
	case raw.err != nil:
		return TransportNetwork, raw.err
	case errors.As(err, &gz):
		return TransportGzip, gz.err
	default:
		return TransportDecode, err
	}
}

// readBody reads a whole error body, decompressing it if labelled gzip.
func readBody(resp *http.Response) ([]byte, error) {
	if strings.EqualFold(resp.Header.Get("Content-Encoding"), "gzip") {
		gr, err := gzip.NewReader(resp.Body)
		if err != nil {
			return nil, err
		}
		defer gr.Close()
		return io.ReadAll(gr)
	}
	return io.ReadAll(resp.Body)
}
