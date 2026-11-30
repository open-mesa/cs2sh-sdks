package cs2sh

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"
)

// ErrUsage is the sentinel every caller-mistake error wraps: an error the SDK
// raises before any I/O, such as an empty item list, a missing API key, a
// live.follow path that is not a live path, or [Rows] on a response it cannot
// flatten. Test with errors.Is(err, cs2sh.ErrUsage).
var ErrUsage = errors.New("cs2sh: usage error")

// usageError is a pre-I/O caller mistake. It matches [ErrUsage] in errors.Is.
type usageError struct{ msg string }

func (e *usageError) Error() string        { return "cs2sh: " + e.msg }
func (e *usageError) Is(target error) bool { return target == ErrUsage }

// newUsageError returns a usage error with a formatted message.
func newUsageError(format string, args ...any) error {
	return &usageError{msg: fmt.Sprintf(format, args...)}
}

var (
	// ErrNoItems is returned, before any I/O, when an item list normalizes to
	// empty. It wraps [ErrUsage].
	ErrNoItems error = &usageError{msg: "items must not be empty"}

	// ErrNoAPIKey is returned, before any I/O, by an operation that needs a
	// key when the client has none: no [WithAPIKey] and an empty or unset
	// CS2SH_API_KEY. It wraps [ErrUsage].
	ErrNoAPIKey error = &usageError{msg: "no API key: pass WithAPIKey or set " + apiKeyEnv}
)

// APIError describes an HTTP response with status >= 400.
//
// Code, Message, and RequestID come from the API's error envelope
// {"error", "message", "request_id", "details"}. Details holds the "details"
// value exactly as sent; DetailsCode, Field, and AllowedValues are parsed from
// it when it is an object carrying those keys.
type APIError struct {
	Status int // HTTP status code
	// Code is the body's top-level "error" string, raw (it may be outside any
	// known set). Empty when the body is not the JSON envelope.
	Code string
	// Message is the body's "message", or the HTTP status text when absent.
	Message string
	// RequestID is "request_id" from the body, else the X-Request-ID header.
	RequestID string

	// Details is the raw "details" JSON value, or nil when absent or null.
	Details json.RawMessage
	// DetailsCode is details.code, the specific reason within Code (for
	// example "unsupported_field" under a validation_error).
	DetailsCode string
	// Field is details.field, the request field the error is about.
	Field string
	// AllowedValues is the values Field accepts: details.allowed_values, else
	// details.allowed (the history and archive validators send allowed).
	AllowedValues []string
	// RetryAfter is the Retry-After header in whole seconds (delta-seconds, or
	// an HTTP-date rounded up, a past date giving 0), or nil when the header
	// is absent or not one of those forms. The header is the only source.
	// When it exceeds the client's cap ([WithMaxRetryAfter]) the client
	// returns this error without waiting.
	RetryAfter *time.Duration
}

func (e *APIError) Error() string {
	var b strings.Builder
	fmt.Fprintf(&b, "cs2sh: %d", e.Status)
	if e.Code != "" {
		fmt.Fprintf(&b, " %s", e.Code)
	}
	fmt.Fprintf(&b, ": %s", e.Message)
	if e.RequestID != "" {
		fmt.Fprintf(&b, " (request_id=%s)", e.RequestID)
	}
	return b.String()
}

// detailsFields is the part of an error's details object the SDK parses.
// Each key decodes independently, so one malformed key leaves the others set.
type detailsFields struct {
	Code          string
	Field         string
	AllowedValues []string
}

// newAPIError builds the error for a >= 400 response from its body and
// headers. It never fails: a body that is not the envelope leaves Code empty
// and Message the status text.
func newAPIError(status int, header http.Header, body []byte, now time.Time) *APIError {
	e := parseErrorResponse(status, body)
	if e.RequestID == "" {
		e.RequestID = header.Get(headerRequestID)
	}
	if d, ok := parseRetryAfter(header.Get("Retry-After"), now); ok {
		e.RetryAfter = &d
	}
	return e
}

// parseErrorResponse decodes the error envelope. Each envelope key is read on
// its own, so a key of the wrong type leaves the others set.
func parseErrorResponse(status int, body []byte) *APIError {
	e := &APIError{Status: status}
	var obj map[string]json.RawMessage
	if len(body) > 0 && json.Unmarshal(body, &obj) == nil {
		_ = json.Unmarshal(obj["error"], &e.Code)
		_ = json.Unmarshal(obj["message"], &e.Message)
		_ = json.Unmarshal(obj["request_id"], &e.RequestID)
		if raw := obj["details"]; len(raw) > 0 && string(raw) != "null" {
			e.Details = raw
			d := parseDetails(raw)
			e.DetailsCode = d.Code
			e.Field = d.Field
			e.AllowedValues = d.AllowedValues
		}
	}
	if e.Message == "" {
		e.Message = http.StatusText(status)
	}
	return e
}

// parseDetails reads the known keys of a details object. A details value that
// is not an object, or a key with an unexpected type, is skipped.
func parseDetails(raw json.RawMessage) detailsFields {
	var obj map[string]json.RawMessage
	if json.Unmarshal(raw, &obj) != nil {
		return detailsFields{}
	}
	var d detailsFields
	_ = json.Unmarshal(obj["code"], &d.Code)
	_ = json.Unmarshal(obj["field"], &d.Field)
	d.AllowedValues = stringList(obj["allowed_values"])
	if d.AllowedValues == nil {
		d.AllowedValues = stringList(obj["allowed"])
	}
	return d
}

// stringList reads the string members of a JSON array, or nil when raw is not
// an array.
func stringList(raw json.RawMessage) []string {
	var values []any
	if len(raw) == 0 || json.Unmarshal(raw, &values) != nil || values == nil {
		return nil
	}
	out := make([]string, 0, len(values))
	for _, v := range values {
		if s, ok := v.(string); ok {
			out = append(out, s)
		}
	}
	return out
}

// detailsObject decodes Details as a generic object, or nil when it is absent
// or not an object.
func (e *APIError) detailsObject() map[string]any {
	if len(e.Details) == 0 {
		return nil
	}
	var obj map[string]any
	if json.Unmarshal(e.Details, &obj) != nil {
		return nil
	}
	return obj
}

// TransportErrorKind classifies a [TransportError].
type TransportErrorKind string

const (
	// TransportNetwork is a connection-level failure: DNS, connect, TLS, a
	// reset, or a body cut off mid-read. Retried.
	TransportNetwork TransportErrorKind = "network"
	// TransportTimeout is the per-attempt timeout ([WithTimeout]) expiring.
	// Retried. A deadline or cancellation on the caller's own context is not a
	// TransportError: the call returns that context's error instead.
	TransportTimeout TransportErrorKind = "timeout"
	// TransportGzip is a 2xx body labelled gzip that does not decompress.
	TransportGzip TransportErrorKind = "gzip"
	// TransportDecode is a 2xx body that is not the expected JSON.
	TransportDecode TransportErrorKind = "decode"
)

// TransportError is a failure with no usable API response: the request never
// got one (network, timeout), or a 2xx body could not be read (gzip, decode).
// Err is the underlying cause, so errors.Is and errors.As see through it, for
// example errors.Is(err, context.DeadlineExceeded) on a timeout.
type TransportError struct {
	Kind      TransportErrorKind
	Method    string // HTTP method of the failed request
	Path      string // request path, without query
	Status    int    // HTTP status when a response arrived (gzip, decode), else 0
	RequestID string // X-Request-ID when a response arrived, else ""
	Err       error
}

func (e *TransportError) Error() string {
	var b strings.Builder
	fmt.Fprintf(&b, "cs2sh: %s %s: %s", e.Method, e.Path, e.Kind)
	if e.Status != 0 {
		fmt.Fprintf(&b, " (status %d)", e.Status)
	}
	if e.Err != nil {
		fmt.Fprintf(&b, ": %v", e.Err)
	}
	if e.RequestID != "" {
		fmt.Fprintf(&b, " (request_id=%s)", e.RequestID)
	}
	return b.String()
}

func (e *TransportError) Unwrap() error { return e.Err }

// Timeout reports whether the per-attempt timeout expired, matching the
// net.Error convention.
func (e *TransportError) Timeout() bool { return e.Kind == TransportTimeout }

// AsAPIError unwraps err to an APIError.
func AsAPIError(err error) (*APIError, bool) {
	var apiErr *APIError
	if errors.As(err, &apiErr) {
		return apiErr, true
	}
	return nil, false
}

// AsTransportError unwraps err to a TransportError.
func AsTransportError(err error) (*TransportError, bool) {
	var tErr *TransportError
	if errors.As(err, &tErr) {
		return tErr, true
	}
	return nil, false
}

// IsValidation reports whether err is a 400 API error.
func IsValidation(err error) bool { return isStatus(err, http.StatusBadRequest) }

// IsUnauthorized reports whether err is a 401 API error (a missing, invalid,
// or expired key).
func IsUnauthorized(err error) bool { return isStatus(err, http.StatusUnauthorized) }

// IsForbidden reports whether err is a 403 API error (plan gating, or a demo
// key out of live requests).
func IsForbidden(err error) bool { return isStatus(err, http.StatusForbidden) }

// IsNotFound reports whether err is a 404 API error.
func IsNotFound(err error) bool { return isStatus(err, http.StatusNotFound) }

// IsRateLimited reports whether err is a 429 API error.
func IsRateLimited(err error) bool { return isStatus(err, http.StatusTooManyRequests) }

// IsServerError reports whether err is a 5xx API error.
func IsServerError(err error) bool {
	e, ok := AsAPIError(err)
	return ok && e.Status >= 500 && e.Status <= 599
}

// IsTransport reports whether err is a [TransportError].
func IsTransport(err error) bool {
	_, ok := AsTransportError(err)
	return ok
}

func isStatus(err error, status int) bool {
	e, ok := AsAPIError(err)
	return ok && e.Status == status
}
