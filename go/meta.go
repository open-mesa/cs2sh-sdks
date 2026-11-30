package cs2sh

import (
	"math"
	"net/http"
	"strconv"
	"strings"
)

// ResponseMeta describes the HTTP response a result was decoded from. Every
// response type exposes it through its Meta method. It is never serialized.
//
// The rate-limit fields mirror the API's headers and are nil when the response
// did not carry that header. As of 2026-11-30 the server sends X-RateLimit-*
// on /v1/live responses, and the X-Live-Demo-* allowance only to demo keys.
type ResponseMeta struct {
	RequestID string // X-Request-ID; empty when absent
	Status    int    // HTTP status code

	// RateLimitLimit is X-RateLimit-Limit, the allowed requests per minute.
	// It can be fractional (0.5 is one request every two minutes).
	RateLimitLimit *float64
	// RateLimitRemaining is X-RateLimit-Remaining, whole requests available now.
	RateLimitRemaining *int
	// RateLimitReset is X-RateLimit-Reset, seconds until the allowance is full.
	RateLimitReset *int
	// LiveDemoLimit is X-Live-Demo-Limit, a demo key's lifetime live allowance.
	LiveDemoLimit *int
	// LiveDemoRemaining is X-Live-Demo-Remaining, what is left of it.
	LiveDemoRemaining *int
}

// respMeta is embedded in every response type to carry its [ResponseMeta]. It
// has no exported fields, so encoding/json neither reads nor writes it, and the
// embedding type gains the exported Meta method. The transport fills it through
// [metaCarrier]; a response type that embeds it needs no other code.
type respMeta struct {
	meta ResponseMeta
}

// Meta returns the metadata of the HTTP response this value was decoded from.
// For an auto-chunked call it is the meta of the last chunk that succeeded.
// The zero value means the value was not produced by a request.
func (m respMeta) Meta() ResponseMeta { return m.meta }

func (m *respMeta) setMeta(v ResponseMeta) { m.meta = v }

// metaCarrier is implemented by a pointer to any type that embeds respMeta.
type metaCarrier interface {
	Meta() ResponseMeta
	setMeta(ResponseMeta)
}

// newResponseMeta reads the metadata headers of a response.
func newResponseMeta(status int, h http.Header) ResponseMeta {
	return ResponseMeta{
		RequestID:          h.Get(headerRequestID),
		Status:             status,
		RateLimitLimit:     headerFloat(h, headerRateLimitLimit),
		RateLimitRemaining: headerInt(h, headerRateLimitRemaining),
		RateLimitReset:     headerInt(h, headerRateLimitReset),
		LiveDemoLimit:      headerInt(h, headerLiveDemoLimit),
		LiveDemoRemaining:  headerInt(h, headerLiveDemoRemaining),
	}
}

// headerInt parses a non-negative integer header, or returns nil when the
// header is absent or not one.
func headerInt(h http.Header, key string) *int {
	v := strings.TrimSpace(h.Get(key))
	if v == "" {
		return nil
	}
	n, err := strconv.Atoi(v)
	if err != nil || n < 0 {
		return nil
	}
	return &n
}

// headerFloat parses a non-negative decimal header, or returns nil when the
// header is absent or not one.
func headerFloat(h http.Header, key string) *float64 {
	v := strings.TrimSpace(h.Get(key))
	if v == "" {
		return nil
	}
	f, err := strconv.ParseFloat(v, 64)
	if err != nil || f < 0 || math.IsNaN(f) || math.IsInf(f, 0) {
		return nil
	}
	return &f
}
