// Package cs2sh is the official Go client for the cs2.sh CS2 skin price API
// (https://api.cs2.sh).
//
// cs2.sh serves current and historical prices for Counter-Strike 2 items,
// keyed by Steam market_hash_name. Sources include Youpin, BUFF, CSFloat,
// Steam, Skinport, C5Game, CS.MONEY, and LIS-SKINS. [SourceCSMoney] quotes
// Market prices. Pass [SourceCSMoneyTrade] explicitly for trade balance.
//
// # Quick start
//
//	import (
//	    "context"
//	    cs2sh "github.com/open-mesa/cs2sh-sdks/go"
//	)
//
//	c := cs2sh.New(cs2sh.WithAPIKey("cs2_..."))
//	resp, err := c.Prices.Latest(context.Background(), cs2sh.LatestPricesParams{
//	    Items: []string{"AK-47 | Redline (Field-Tested)"},
//	})
//	if err != nil {
//	    // ...
//	}
//	item := resp.Items["AK-47 | Redline (Field-Tested)"]
//	if ask := cs2sh.BestAsk(item); ask != nil {
//	    fmt.Printf("best ask: %.2f %s\n", *ask, resp.Currency)
//	}
//
// # Authentication
//
// Every /v1 endpoint requires an API key sent as "Authorization: Bearer <key>".
// GET /health is the only unauthenticated route. Configure the key with
// [WithAPIKey]; without it [New] reads the CS2SH_API_KEY environment variable.
// Calling an authenticated endpoint with no key returns [ErrNoAPIKey] before
// any request is sent.
//
// # Transport and gzip
//
// The client sends "Accept-Encoding: gzip" on every call and decompresses 2xx
// bodies itself; callers never handle compression.
//
// # Resources
//
// A single [Client] exposes resource groups that mirror the API surface:
//
//	c.Prices.Latest / Prices.LatestAll / Prices.History
//	c.Market.Buff.Latest / Market.Buff.History
//	c.Market.Steam.Latest / Market.Steam.History
//	c.Market.CSFloat.Latest / Market.CSFloat.History
//	c.Archive.History / Archive.CSFloat / Archive.Steam / Archive.Buff / Archive.Youpin
//	c.Liquidity.Items
//	c.Schema / c.FX / c.SteamFX / c.SteamFXHistory / c.Health / c.Account
//	c.Sales.CSFloat, with Pages and Iter
//	c.Live.Capabilities
//	c.Live.CSMoney.Listings / ListingDetail / BotListings / BotListingDetail / BotOverstock
//	c.Live.<Market>.<Operation>, with Raw, Options, Pages, and Iter forms
//	c.Live.Follow
//
// The resource methods are generated from the SDK spec (the *_gen.go files);
// the runtime and helpers are written by hand. Methods with request options
// take a <Name>Params struct whose fields carry the wire names; unset optional
// fields are omitted so the server applies its documented defaults. All
// request methods are context-first; cancel or time out a call by passing a
// derived context. On auto-chunked methods and iterators the context spans
// every request the call makes.
//
// # Pagination
//
// A paginated operation has a Pages method that yields one response per page,
// following page.next_cursor and sending the cursor alone, and, where the
// response has a row list, an Iter method that yields the rows. Both are
// [iter.Seq2] values: range over them, and stop early with break; nothing is
// fetched before the loop asks for it.
//
//	for sale, err := range c.Sales.CSFloatIter(ctx, cs2sh.SalesParams{MarketHashName: name}) {
//	    if err != nil {
//	        return err
//	    }
//	    fmt.Println(sale.Time, cs2sh.Deref(sale.Price))
//	}
//
// # Live data
//
// Each live operation has a structured form (typed response), a Raw form (the
// marketplace's own payload as [json.RawMessage]), and an Options form (the
// values a field accepts). Live responses carry follow-up queries, such as a
// listing's DetailQuery or an option's Query; [LiveResource.Follow] sends one
// and returns the matching structured response as a [LiveResult].
//
// # Retries and timeouts
//
// Each HTTP attempt is bounded by a per-attempt timeout, 30 s by default
// ([WithTimeout]); a context deadline bounds the whole call, retries included.
// Network errors, attempt timeouts, and HTTP 408, 429, 500, 502, 503, and 504
// are retried, twice by default ([WithMaxRetries]), on every endpoint: all of
// them are reads. The wait before a retry is the server's Retry-After header
// (whole delta-seconds or an HTTP-date) when it sent one, otherwise
// full-jitter exponential backoff (up to 0.5 s, doubling per retry, capped at
// 8 s). A Retry-After above 60 s ([WithMaxRetryAfter]) is not waited out: the
// call returns the [*APIError] at once with RetryAfter set.
//
// # Response metadata
//
// Every response type has a Meta method returning a [ResponseMeta]: the
// X-Request-ID, the HTTP status, and the X-RateLimit-* and X-Live-Demo-*
// allowance headers when the server sent them. An auto-chunked response
// carries the meta of its last successful chunk. Meta is never serialized.
//
// # Unknown fields
//
// Every response object keeps the fields this SDK version does not model, as
// sent, in its Extra map, and writes them back when marshalled. A new server
// field never breaks decoding. Response enums are plain named strings, so an
// unrecognized value decodes as is.
//
// # Currency
//
// Every priced endpoint accepts an optional [Currency]. Every price in a
// response is in that response's currency field. The SDK never converts money
// itself; [Client.FX] returns the rates the server uses.
//
// # Batching
//
// POST endpoints accept at most 100 item names per request (counted after
// trimming and de-duplication). Methods that take items auto-chunk larger lists
// into <=100-item requests and merge the responses (items maps merged, errors
// concatenated). An item two chunks both return, such as a base item and one
// of its Doppler phases requested in different chunks, is combined: variants
// are unioned and the base series is kept. Chunks are sent one at a time, in
// order. On a non-foldable mid-batch error the returned response may be
// non-nil, carrying the chunks already fetched.
//
// # Partial success and errors
//
// A 200 response may carry a non-empty Errors slice describing per-item
// failures (for example unknown_item or not_in_cache). That is not a failed
// request: the items map still holds the successful results.
//
// A caller mistake caught before any request (no API key, an empty item list,
// a follow query for a path that is not a live path) wraps [ErrUsage]; check
// it with errors.Is. HTTP status >= 400 is returned as an [*APIError] carrying
// the status, the error code (empty when the body has none) and message, the
// request id, the raw details, and the parsed details code, field, allowed
// values, and Retry-After. Classify it with [IsValidation], [IsUnauthorized],
// [IsForbidden], [IsNotFound], [IsRateLimited], [IsServerError], or
// [AsAPIError]. A failure with no usable response (network, attempt timeout,
// a 2xx body that is not valid gzip or JSON) is a [*TransportError]; see
// [AsTransportError] and [IsTransport]. A call whose own context ends returns
// that context's error.
//
// # Helpers
//
// [BestAsk], [BestBid], and the BestAskEntry and BestBidEntry methods pick
// the best price across sources; [GetVariant] finds a variant by its version
// code; the [SteamOrderbookTop] and [SteamOrderbookDepth] methods compute mid,
// spread, depth within a band, and the cost to fill a quantity. [Rows]
// flattens a price, history, archive, market book, liquidity, schema, or sales
// response into a [Table] whose columns come from the generated rows table, the
// same way in every cs2.sh SDK, and [Table.WriteCSV] writes it as CSV.
//
// This package depends only on the Go standard library.
package cs2sh
