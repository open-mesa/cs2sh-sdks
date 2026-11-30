package cs2sh

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"reflect"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestParseErrorResponseKnownCodes(t *testing.T) {
	cases := []struct {
		name    string
		status  int
		body    string
		code    string
		message string
	}{
		{
			name:    "validation",
			status:  400,
			body:    `{"error":"validation_error","message":"max 100 items per request","details":{"field":"items","max":100,"got":250}}`,
			code:    "validation_error",
			message: "max 100 items per request",
		},
		{
			name:    "unauthorized",
			status:  401,
			body:    `{"error":"unauthorized","message":"invalid API key format"}`,
			code:    "unauthorized",
			message: "invalid API key format",
		},
		{
			name:    "forbidden",
			status:  403,
			body:    `{"error":"forbidden","message":"Your plan only has access to latest endpoints. Upgrade to Scale for full API access.","details":null}`,
			code:    "forbidden",
			message: "Your plan only has access to latest endpoints. Upgrade to Scale for full API access.",
		},
		{
			name:    "not_found",
			status:  404,
			body:    `{"error":"not_found","message":"no requested items found in latest cache; try /history"}`,
			code:    "not_found",
			message: "no requested items found in latest cache; try /history",
		},
		{
			name:    "rate_limited",
			status:  429,
			body:    `{"error":"rate_limited","message":"rate limited"}`,
			code:    "rate_limited",
			message: "rate limited",
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			e := parseErrorResponse(tc.status, []byte(tc.body))
			if e == nil {
				t.Fatal("parseErrorResponse returned nil")
			}
			if e.Status != tc.status {
				t.Fatalf("Status = %d, want %d", e.Status, tc.status)
			}
			if e.Code != tc.code {
				t.Fatalf("Code = %q, want %q", e.Code, tc.code)
			}
			if e.Message != tc.message {
				t.Fatalf("Message = %q, want %q", e.Message, tc.message)
			}
		})
	}
}

func TestParseErrorResponseDetails(t *testing.T) {
	// Details is kept exactly as sent; the known keys are parsed beside it.
	details := `{"code":"unsupported_currency","field":"currency","allowed_values":["EUR","USD",7],"retry_after_seconds":3,"max":100}`
	body := `{"error":"validation_error","message":"bad currency","request_id":"r1","details":` + details + `}`
	e := parseErrorResponse(400, []byte(body))
	if string(e.Details) != details {
		t.Fatalf("Details = %s, want the raw value %s", e.Details, details)
	}
	if e.DetailsCode != "unsupported_currency" {
		t.Fatalf("DetailsCode = %q", e.DetailsCode)
	}
	if e.Field != "currency" {
		t.Fatalf("Field = %q", e.Field)
	}
	if !reflect.DeepEqual(e.AllowedValues, []string{"EUR", "USD"}) {
		t.Fatalf("AllowedValues = %v, want the string entries [EUR USD]", e.AllowedValues)
	}
	if e.RetryAfter != nil {
		t.Fatalf("RetryAfter = %v, want nil: details.retry_after_seconds is not a source (R21)", *e.RetryAfter)
	}
	var obj map[string]any
	if err := json.Unmarshal(e.Details, &obj); err != nil || obj["max"].(float64) != 100 {
		t.Fatalf("raw Details must round-trip unparsed keys: %v %v", obj, err)
	}
}

func TestParseErrorResponseAllowedFallback(t *testing.T) {
	// History and archive validators send details.allowed; sales and live send
	// allowed_values, which wins when both are present.
	e := parseErrorResponse(400, []byte(`{"error":"validation_error","message":"m","details":{"field":"interval","allowed":["1h","1d"]}}`))
	if !reflect.DeepEqual(e.AllowedValues, []string{"1h", "1d"}) {
		t.Fatalf("AllowedValues = %v, want details.allowed", e.AllowedValues)
	}
	e = parseErrorResponse(400, []byte(`{"error":"validation_error","message":"m","details":{"allowed":["x"],"allowed_values":["y"]}}`))
	if !reflect.DeepEqual(e.AllowedValues, []string{"y"}) {
		t.Fatalf("AllowedValues = %v, want allowed_values first", e.AllowedValues)
	}
	e = parseErrorResponse(400, []byte(`{"error":"validation_error","message":"m","details":{"allowed_values":[]}}`))
	if e.AllowedValues == nil || len(e.AllowedValues) != 0 {
		t.Fatalf("an empty allowed_values list must stay an empty list, got %#v", e.AllowedValues)
	}
}

func TestParseErrorResponseDetailsShapes(t *testing.T) {
	cases := map[string]string{
		"absent": `{"error":"forbidden","message":"plan"}`,
		"null":   `{"error":"forbidden","message":"plan","details":null}`,
	}
	for name, body := range cases {
		e := parseErrorResponse(403, []byte(body))
		if e.Details != nil || e.DetailsCode != "" || e.Field != "" || e.AllowedValues != nil || e.RetryAfter != nil {
			t.Fatalf("%s details: got %+v, want all detail fields empty", name, e)
		}
		if e.Code != "forbidden" || e.Message != "plan" {
			t.Fatalf("%s details: envelope lost: %+v", name, e)
		}
	}
	// A details value that is not an object, or a key of the wrong type, must
	// not cost the envelope or the other keys.
	e := parseErrorResponse(400, []byte(`{"error":"validation_error","message":"m","details":["a","b"]}`))
	if e.Code != "validation_error" || e.Message != "m" || string(e.Details) != `["a","b"]` {
		t.Fatalf("array details: %+v", e)
	}
	e = parseErrorResponse(400, []byte(`{"error":"validation_error","message":"m","details":{"code":5,"field":"items"}}`))
	if e.DetailsCode != "" || e.Field != "items" {
		t.Fatalf("mistyped details.code: DetailsCode=%q Field=%q, want \"\" and items", e.DetailsCode, e.Field)
	}
}

func TestNewAPIErrorHeaders(t *testing.T) {
	now := time.Date(2026, 11, 30, 12, 0, 0, 0, time.UTC)
	h := http.Header{}
	h.Set("X-Request-ID", "hdr-id")
	h.Set("Retry-After", "7")

	// request_id falls back to the X-Request-ID header.
	e := newAPIError(429, h, []byte(`{"error":"rate_limited","message":"slow"}`), now)
	if e.RequestID != "hdr-id" {
		t.Fatalf("RequestID = %q, want the X-Request-ID header", e.RequestID)
	}
	if e.RetryAfter == nil || *e.RetryAfter != 7*time.Second {
		t.Fatalf("RetryAfter = %v, want 7s from the header", e.RetryAfter)
	}
	// The body's request_id wins; the header is the only Retry-After source.
	e = newAPIError(429, h, []byte(`{"error":"rate_limited","message":"slow","request_id":"body-id","details":{"retry_after_seconds":30}}`), now)
	if e.RequestID != "body-id" {
		t.Fatalf("RequestID = %q, want the body's", e.RequestID)
	}
	if e.RetryAfter == nil || *e.RetryAfter != 7*time.Second {
		t.Fatalf("RetryAfter = %v, want the header's 7s over details' 30s", e.RetryAfter)
	}
	// Without the header there is no Retry-After, whatever details says.
	e = newAPIError(429, http.Header{}, []byte(`{"error":"rate_limited","message":"slow","details":{"retry_after_seconds":30}}`), now)
	if e.RetryAfter != nil {
		t.Fatalf("RetryAfter = %v, want nil without the header", *e.RetryAfter)
	}
	// A non-JSON error body still gets the header request id, and no code.
	e = newAPIError(502, h, []byte("<html>bad gateway</html>"), now)
	if e.RequestID != "hdr-id" || e.Code != "" {
		t.Fatalf("non-JSON body: %+v", e)
	}
}

func TestParseRetryAfter(t *testing.T) {
	now := time.Date(2026, 11, 30, 12, 0, 0, 0, time.UTC)
	cases := []struct {
		in   string
		want time.Duration
		ok   bool
	}{
		{"", 0, false},
		{"0", 0, true},
		{"5", 5 * time.Second, true},
		{" 120 ", 120 * time.Second, true},
		{"-1", 0, false},
		{"+5", 0, false},
		{"1.5", 0, false},
		{"soon", 0, false},
		{now.Add(90 * time.Second).Format(http.TimeFormat), 90 * time.Second, true},
		{now.Add(-time.Minute).Format(http.TimeFormat), 0, true},   // past date: no wait
		{"Sunday, 30-Nov-26 12:00:10 GMT", 10 * time.Second, true}, // RFC 850
		{"99999999999999999", 1e9 * time.Second, true},             // clamped, no overflow
	}
	for _, tc := range cases {
		got, ok := parseRetryAfter(tc.in, now)
		if got != tc.want || ok != tc.ok {
			t.Errorf("parseRetryAfter(%q) = (%v, %v), want (%v, %v)", tc.in, got, ok, tc.want, tc.ok)
		}
	}
	// An HTTP-date is rounded up to whole seconds.
	later := now.Add(300 * time.Millisecond)
	if got, ok := parseRetryAfter(now.Add(5*time.Second).Format(http.TimeFormat), later); !ok || got != 5*time.Second {
		t.Errorf("4.7s until the date = %v, want 5s", got)
	}
}

func TestParseErrorResponseRequestID(t *testing.T) {
	e := parseErrorResponse(404, []byte(`{"error":"not_found","message":"x","request_id":"req-from-body"}`))
	if e.RequestID != "req-from-body" {
		t.Fatalf("RequestID from body = %q, want %q", e.RequestID, "req-from-body")
	}
	e = parseErrorResponse(404, []byte(`{"error":"not_found","message":"x"}`))
	if e.RequestID != "" {
		t.Fatalf("RequestID without body request_id = %q, want empty", e.RequestID)
	}
}

func TestParseErrorResponseNonJSON(t *testing.T) {
	e := parseErrorResponse(503, []byte("<html>upstream is down</html>"))
	if e.Status != 503 {
		t.Fatalf("Status = %d, want 503", e.Status)
	}
	if e.Code != "" {
		t.Fatalf("Code = %q, want empty (null) for a body that is not the envelope", e.Code)
	}
	if e.Message != http.StatusText(503) {
		t.Fatalf("Message = %q, want %q", e.Message, http.StatusText(503))
	}
	if e.RequestID != "" {
		t.Fatalf("RequestID = %q, want empty", e.RequestID)
	}
	if s := e.Error(); s != "cs2sh: 503: Service Unavailable" {
		t.Fatalf("Error() = %q", s)
	}
}

func TestPredicates(t *testing.T) {
	cases := []struct {
		name string
		pred func(error) bool
		st   int
		code string
	}{
		{"unauthorized", IsUnauthorized, 401, "unauthorized"},
		{"forbidden", IsForbidden, 403, "forbidden"},
		{"rate_limited", IsRateLimited, 429, "rate_limited"},
		{"validation", IsValidation, 400, "validation_error"},
		{"not_found", IsNotFound, 404, "not_found"},
		{"server_error", IsServerError, 503, ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if !tc.pred(&APIError{Status: tc.st}) {
				t.Fatalf("%s predicate should match status %d", tc.name, tc.st)
			}
			// The class is the status alone (R20): a code under another
			// status does not match.
			if tc.code != "" && tc.pred(&APIError{Status: 413, Code: tc.code}) {
				t.Fatalf("%s predicate must not match code %q on status 413", tc.name, tc.code)
			}
			if tc.pred(&APIError{Status: 418, Code: "teapot"}) {
				t.Fatalf("%s predicate should not match an unrelated APIError", tc.name)
			}
			if tc.pred(nil) {
				t.Fatalf("%s predicate should be false for nil", tc.name)
			}
			if tc.pred(errors.New("plain")) {
				t.Fatalf("%s predicate should be false for a plain error", tc.name)
			}
		})
	}
}

func TestIsServerErrorRange(t *testing.T) {
	for _, st := range []int{500, 501, 502, 503, 504, 599} {
		if !IsServerError(&APIError{Status: st}) {
			t.Errorf("IsServerError(%d) = false, want true", st)
		}
	}
	for _, st := range []int{400, 404, 429, 499, 600} {
		if IsServerError(&APIError{Status: st}) {
			t.Errorf("IsServerError(%d) = true, want false", st)
		}
	}
	if IsServerError(&TransportError{Kind: TransportNetwork}) {
		t.Error("a TransportError is not a server error")
	}
}

func TestTransportErrorUnwrapsAndClassifies(t *testing.T) {
	cause := context.DeadlineExceeded
	te := &TransportError{Kind: TransportTimeout, Method: "POST", Path: "/v1/prices/history", Status: 0, Err: cause}
	wrapped := fmt.Errorf("outer: %w", te)

	if !errors.Is(wrapped, context.DeadlineExceeded) {
		t.Fatal("errors.Is must see the cause through a TransportError")
	}
	got, ok := AsTransportError(wrapped)
	if !ok || got != te {
		t.Fatalf("AsTransportError = %v, %v", got, ok)
	}
	if !IsTransport(wrapped) || !te.Timeout() {
		t.Fatal("IsTransport and Timeout must report the timeout")
	}
	var netLike interface{ Timeout() bool }
	if !errors.As(wrapped, &netLike) || !netLike.Timeout() {
		t.Fatal("TransportError must satisfy the net.Error-style Timeout() interface")
	}
	if (&TransportError{Kind: TransportDecode}).Timeout() {
		t.Fatal("a decode failure is not a timeout")
	}
	s := (&TransportError{Kind: TransportDecode, Method: "GET", Path: "/v1/fx", Status: 200, RequestID: "rid", Err: errors.New("bad json")}).Error()
	for _, want := range []string{"GET", "/v1/fx", "decode", "200", "bad json", "rid"} {
		if !strings.Contains(s, want) {
			t.Fatalf("Error() = %q, missing %q", s, want)
		}
	}
	if IsTransport(&APIError{Status: 500}) || IsTransport(nil) {
		t.Fatal("IsTransport must be false for API errors and nil")
	}
	if _, ok := AsAPIError(te); ok {
		t.Fatal("a TransportError is not an APIError")
	}
}

func TestAsAPIError(t *testing.T) {
	orig := &APIError{Status: 403, Code: "forbidden", Message: "nope"}
	wrapped := fmt.Errorf("calling endpoint: %w", orig)

	got, ok := AsAPIError(wrapped)
	if !ok {
		t.Fatal("AsAPIError should unwrap a wrapped *APIError")
	}
	if got != orig {
		t.Fatalf("AsAPIError returned %v, want the original", got)
	}
	if !IsForbidden(wrapped) {
		t.Fatal("IsForbidden should see through the wrap")
	}

	if _, ok := AsAPIError(errors.New("plain")); ok {
		t.Fatal("AsAPIError should return false for a non-APIError")
	}
	if _, ok := AsAPIError(nil); ok {
		t.Fatal("AsAPIError should return false for nil")
	}
}

func TestAPIErrorString(t *testing.T) {
	e := &APIError{Status: 429, Code: "rate_limited", Message: "rate limited"}
	s := e.Error()
	if !strings.Contains(s, "rate_limited") || !strings.Contains(s, "rate limited") {
		t.Fatalf("Error() = %q, must mention code and message", s)
	}
	if !strings.Contains(s, strconv.Itoa(429)) {
		t.Fatalf("Error() = %q, must mention status", s)
	}
}

func TestErrNoItemsDefined(t *testing.T) {
	if ErrNoItems == nil {
		t.Fatal("ErrNoItems sentinel must be defined")
	}
	if !errors.Is(ErrNoItems, ErrNoItems) || !errors.Is(ErrNoItems, ErrUsage) {
		t.Fatal("ErrNoItems should match itself and ErrUsage with errors.Is")
	}
}
