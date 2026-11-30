package cs2sh

import (
	"net/http"
	"time"
)

// Option configures a Client.
type Option func(*Client)

// WithAPIKey sets the bearer token for authenticated requests. Without it (or
// with an empty key) [New] reads the CS2SH_API_KEY environment variable.
func WithAPIKey(key string) Option {
	return func(c *Client) {
		c.apiKey = key
	}
}

// WithBaseURL overrides the API base URL.
func WithBaseURL(u string) Option {
	return func(c *Client) {
		if u != "" {
			c.baseURL = u
		}
	}
}

// WithHTTPClient supplies a custom transport stack. The client is used as
// given and never modified. The per-attempt timeout ([WithTimeout]) is applied
// through each request's context, so a Timeout set on h bounds attempts too.
func WithHTTPClient(h *http.Client) Option {
	return func(c *Client) {
		if h != nil {
			c.httpClient = h
		}
	}
}

// WithMaxRetries sets how many times a retryable failure is retried after the
// first attempt. Default: 2 (3 attempts). Negative values become 0.
//
// Retryable failures are network errors, the per-attempt timeout, and HTTP
// 408, 429, 500, 502, 503, and 504. The wait before a retry is the server's
// Retry-After when it sent one (see [WithMaxRetryAfter]), otherwise
// full-jitter exponential backoff: a uniform random wait of up to 0.5 s
// doubled per retry, capped at 8 s.
func WithMaxRetries(n int) Option {
	return func(c *Client) {
		if n < 0 {
			n = 0
		}
		c.maxRetries = n
	}
}

// WithMaxRetryAfter caps the server Retry-After the client waits out before
// retrying. A larger Retry-After is not waited: the call returns the
// [*APIError] with RetryAfter set at once. Default: 60 s. Negative values
// become 0, which retries only on a zero Retry-After.
func WithMaxRetryAfter(d time.Duration) Option {
	return func(c *Client) {
		if d < 0 {
			d = 0
		}
		c.maxRetryAfter = d
	}
}

// WithTimeout bounds each HTTP attempt, from sending the request to reading
// the end of the body. Default: 30 s. Zero or negative disables the bound.
// An attempt that times out fails with a [*TransportError] of kind
// [TransportTimeout] and is retried. To bound a whole call, retries included,
// pass a context with a deadline.
func WithTimeout(d time.Duration) Option {
	return func(c *Client) {
		if d < 0 {
			d = 0
		}
		c.timeout = d
	}
}

// WithUserAgent overrides the User-Agent header.
func WithUserAgent(ua string) Option {
	return func(c *Client) {
		if ua != "" {
			c.userAgent = ua
		}
	}
}

// WithRequestsPerSecond paces physical sends, including retries.
func WithRequestsPerSecond(f float64) Option {
	return func(c *Client) {
		if f > 0 {
			c.minSendInterval = time.Duration(float64(time.Second) / f)
		}
	}
}
