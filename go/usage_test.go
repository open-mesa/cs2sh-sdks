package cs2sh

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
)

// A filtered call whose item arguments all normalize away (empty / whitespace
// only) must fail fast with ErrNoItems and make NO network call; it must never
// silently fall back to the ~100 MB GET all-items dump.
func TestLatest_AllWhitespaceItems_NoNetworkNoDump(t *testing.T) {
	srv, rec := newFixtureServer(t, loadFixture(t, "latest-prices.json"))
	c := newTestClient(srv)

	if _, err := c.Prices.Latest(context.Background(), LatestPricesParams{Items: []string{"  ", "", "\t"}}); !errors.Is(err, ErrNoItems) {
		t.Fatalf("expected ErrNoItems, got %v", err)
	}
	if n := rec.Count(); n != 0 {
		t.Fatalf("expected 0 HTTP calls for all-whitespace items, got %d", n)
	}
}

// An empty Items list is a caller mistake, not a request for the all-items
// dump: it fails fast with ErrNoItems and makes NO network call. The dump is
// reached exclusively via LatestAll.
func TestLatest_NoItems_ErrNoItemsNoNetwork(t *testing.T) {
	srv, rec := newFixtureServer(t, loadFixture(t, "latest-prices.json"))
	c := newTestClient(srv)

	if _, err := c.Prices.Latest(context.Background(), LatestPricesParams{}); !errors.Is(err, ErrNoItems) {
		t.Fatalf("expected ErrNoItems for empty Items, got %v", err)
	}
	if n := rec.Count(); n != 0 {
		t.Fatalf("expected 0 HTTP calls for empty Items, got %d", n)
	}
}

// Every chunked operation, and every operation that needs a key, raises its
// usage error before any I/O, and the error wraps ErrUsage.
func TestUsageErrorsBeforeIO(t *testing.T) {
	srv, rec := newFixtureServer(t, loadFixture(t, "latest-prices.json"))
	ctx := context.Background()
	chunked := irChunked(t)
	auth := irAuth(t)
	t.Setenv(apiKeyEnv, "")
	keyless := New(WithBaseURL(srv.URL), WithHTTPClient(srv.Client()))
	c := newTestClient(srv)
	for id, op := range conformanceOps {
		if chunked[id] {
			_, err := op.call(ctx, c, json.RawMessage(`{"items":[" ",""]}`))
			if !errors.Is(err, ErrNoItems) || !errors.Is(err, ErrUsage) {
				t.Errorf("%s with blank items: %v, want ErrNoItems wrapping ErrUsage", id, err)
			}
		}
		params := json.RawMessage(`{}`)
		if chunked[id] {
			params = json.RawMessage(`{"items":["x"]}`)
		}
		_, err := op.call(ctx, keyless, params)
		switch {
		case auth[id] == "none" && err != nil:
			t.Errorf("%s needs no key, got %v", id, err)
		case auth[id] != "none" && (!errors.Is(err, ErrNoAPIKey) || !errors.Is(err, ErrUsage)):
			t.Errorf("%s without a key: %v, want ErrNoAPIKey wrapping ErrUsage", id, err)
		}
	}
	if n := rec.Count(); n != 1 {
		t.Fatalf("expected exactly the one keyless health call, got %d requests", n)
	}
}
