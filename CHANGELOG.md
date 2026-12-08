# Changelog

The Go module `github.com/open-mesa/cs2sh-sdks/go`, the Python package `cs2sh` and the
npm package `@cs2sh/client` share one version and one changelog. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## 0.1.1 - 2026-12-07

No SDK code changes.

### Changed

- npm: `@cs2sh/client` 0.1.0 was published to npm by hand on 2026-12-07,
  because the release workflow skipped npm while the package did not exist.
  From this version on, the release workflow publishes it through trusted
  publishing.
- The release workflow's npm job fails when it cannot publish, instead of
  passing with a warning.

## 0.1.0 - 2026-12-04

First release of all three SDKs, as 0.1.0.

### Added

- Clients: Go `cs2sh.New`, Python `Client` and `AsyncClient`, TypeScript
  `Client`. The API key is the one passed in, else the `CS2SH_API_KEY`
  environment variable.
- Endpoints, grouped by URL:
  - `prices`: latest (item list), latest for every item, history.
  - `market.buff`, `market.steam`, `market.csfloat`: latest and history.
  - `archive`: history, csfloat, steam, buff, youpin.
  - `liquidity.items`, `schema`, `fx`, `health`, `account`.
  - `sales.csfloat`.
  - `live.capabilities`, and for each live market and operation (csfloat:
    listings, listing_detail, store, buy_orders; steam: listings, search,
    buy_orders; youpin: listings, listing_detail, store, buy_orders, search,
    float_rank) a structured call, a raw call and an options call, plus
    `live.follow`.
  - The live, sales and account routes are not yet in the public API docs.
- Requests: optional parameters that are not set are left out of the request,
  responses are requested gzip-compressed, and the `currency` parameter is
  passed where the API takes one. Prices are returned as sent, in the
  response's `currency`, never converted.
- Item lists: names are trimmed and deduplicated, then sent in chunks of 100,
  one after another, and the chunk results are merged in order into one
  response. A chunk in which every item is invalid or missing adds its
  per-item errors to `errors` instead of failing the call. Any other failure
  stops the call and raises with the results merged so far.
- Pagination: sales and paginated live operations have `pages` (each page)
  and `iter` (each row), which follow `page.next_cursor` one request at a
  time.
- Retries: network failures, timeouts, and HTTP 408, 429, 500, 502, 503 and
  504 are retried, twice by default. A `Retry-After` header sets the wait; one
  above 60 seconds is not waited out and the error is raised at once. Without
  the header the wait is a random backoff of at most 8 seconds.
- Errors: API errors are told apart by status (400, 401, 403, 404, 429, 5xx,
  any other status): an error class per status in Python and TypeScript,
  predicates on `*APIError` in Go. Transport failures and caller mistakes
  caught before any request have their own errors. API errors carry the
  status, the body's error code, message, request id and details, the allowed
  values when the server lists them, and the `Retry-After` value.
- Response metadata: every response exposes its status, request id and rate
  limit headers.
- Parsing: unknown fields are kept, unknown enum values are accepted,
  timestamps stay strings, and large integers keep every digit.
- Rows and CSV: Go `Rows` and `Table.WriteCSV`; Python `to_rows`, `to_csv`,
  `rows_to_csv` and `cs2sh.pandas.to_dataframe`; TypeScript `toRows`, `toCsv`
  and `rowsToCsv`. The three produce the same columns and byte-identical CSV
  for the same response.
- Helpers: best ask and best bid across sources, variant lookup, and Steam
  orderbook depth.
