# SDK conformance cases

Language-neutral behavior cases. Each SDK has one runner that executes every
file in `cases/` against its real client, with a mock HTTP server, a fake
sleeper and a fake clock. Behavior is specified once, here; a case that passes
in one SDK and fails in another is a defect in the failing SDK.

`codegen/check_conformance.py` validates every case against `spec/ir.json`
(operation ids, parameter names, fixtures, paths) and runs as part of
`codegen/generate.py --check`.

## Case file

One case per file, `cases/<id>.json`:

```json
{
  "id": "prices-latest-request",
  "description": "What the case proves, in one sentence.",
  "operation": "prices.latest",
  "mode": "call",
  "depends_on_unreleased": false,
  "client": {"api_key": "test-key"},
  "params": {"items": ["AWP | Asiimov (Field-Tested)"], "currency": "EUR"},
  "responses": [
    {"status": 200, "headers": {"X-Request-ID": "req-1"}, "body_fixture": "latest-prices-eur.json"}
  ],
  "expect": {
    "requests": [
      {"method": "POST", "path": "/v1/prices/latest",
       "json": {"items": ["AWP | Asiimov (Field-Tested)"], "currency": "EUR"}}
    ],
    "result": [{"path": ["currency"], "equals": "EUR"}],
    "meta": {"request_id": "req-1", "status": 200},
    "sleeps": []
  }
}
```

| Key | Meaning |
| --- | --- |
| `id` | The file stem. |
| `operation` | An IR operation id (`spec/ir.json`), or `live.follow`. |
| `mode` | `call` (default): one method call. `pages`: the operation's page iterator. `iter`: its row iterator. `follow`: `live.follow(params)`. `rows`: one method call, then the generic row flattener and CSV writer on its result (R29-R31). |
| `take` | `pages` and `iter` only: consume at most this many elements, then stop. Iterators are lazy, so no request is made for an element not consumed. Without `take`, consume to the end. |
| `depends_on_unreleased` | `true` exactly when the operation (or, for `follow`, the followed path) is `unreleased` in the IR. Runners may report these separately; they still run against the mock. |
| `client` | Client construction. `api_key` (default `"test-key"`; `null` = no explicit key), `env` (environment variables the client sees; default none), `max_retries`, `retry_after_cap_seconds`, `now` (RFC 3339 instant the fake clock returns, for `Retry-After` HTTP-dates). Unlisted settings keep their defaults. The base URL is always the mock server. |
| `params` | The call's parameters by **wire name** (Go: unmarshal into the params struct; Python: keyword arguments; TypeScript: the params object). `follow` mode: `{"path", "body"}`. |
| `responses` | Canned HTTP responses served in order, one per request, whatever the request. A request beyond the list fails the case. |
| `expect.requests` | Exactly these requests, in order. |
| `expect.result` | Checks on the returned value (success only). |
| `expect.meta` | Checks on the returned value's response metadata (success, `call` and `follow` modes). |
| `expect.rows` | `rows` mode only: `count` (rows the flattener returns) and `lines` (CSV lines by index, `"0"` the header, negative from the end). |
| `expect.error` | The call must fail with this error. Exactly one of `result` (`rows` in `rows` mode) and `error` is present. In `rows` mode a `usage` error comes from the flattener, after the request. |
| `expect.sleeps` | Exactly these sleeps, in order (default: none). |

### Responses

```json
{"status": 200, "headers": {"X-Request-ID": "r1"}, "body_fixture": "fx.json", "encoding": "gzip"}
{"status": 503, "headers": {"Retry-After": "2"}, "body": {"error": "service_unavailable", "message": "..."}}
{"status": 200, "body_text": "<html>not json</html>"}
{"transport_error": "connection_reset"}
```

- Exactly one body source: `body` (inline JSON), `body_fixture` (a file in
  `shared/fixtures/`, served byte for byte), `body_text` (raw text), or none
  (empty body). JSON bodies get `Content-Type: application/json`.
- `encoding`: `gzip` (compress, `Content-Encoding: gzip`), `identity`, or
  `corrupt_gzip` (`Content-Encoding: gzip` over bytes that are not gzip).
  Default: `gzip` for 2xx, `identity` otherwise, as the API does.
- `transport_error`: the connection fails before any response (close the
  socket, or have the injected transport raise a connection error).

### Requests

```json
{"method": "GET", "path": "/v1/prices/latest", "query": [["currency", "EUR"], ["sources", "buff,youpin"]]}
{"method": "POST", "path": "/v1/sales/csfloat", "json": {"cursor": "abc"}, "headers": {"Authorization": "Bearer env-key"}}
```

- `query`: the decoded query pairs sorted by key, then value. Default `[]`
  (no query string at all).
- `json`: the body parsed as JSON must deep-equal this (object key order is
  irrelevant; numbers compare numerically). Omitted: the request has no body.
- `headers`: these headers must be present with these values.
  `headers_absent`: these must not be present.
- Every request is also checked implicitly (rule R1): `Accept-Encoding: gzip`;
  `Authorization: Bearer <effective key>` unless the operation's `auth` is
  `none` or the case lists `Authorization` in `headers_absent`;
  `Content-Type: application/json` on a request with a body.

### Result checks

A check addresses the result serialized back to JSON with wire field names,
unknown fields included. In `pages` mode the result is the array of pages; in
`iter` mode the array of rows.

```json
{"path": ["items", "AWP | Asiimov (Field-Tested)", "buff", "ask"], "equals": 72.329154}
{"path": ["errors"], "count": 1}
{"path": ["items", "X", "variants"], "present": false}
{"path": ["items", "Y", "ids", "c5game"], "integer_text": "1057744043233132544"}
```

- `path`: object keys and array indexes; `[]` is the whole result.
- `equals`: deep JSON equality; numbers compare numerically.
- `count`: the length of the array or object at the path.
- `present`: `true` means the path resolves to a non-null value; `false` means
  it is missing or null (so SDKs may model absent and null alike).
- `integer_text`: the integer at the path, written in decimal, is exactly this
  text (for integers above 2^53, which a JSON double cannot hold).

### Meta checks

`request_id`, `status`, `rate_limit_limit`, `rate_limit_remaining`,
`rate_limit_reset`, `live_demo_limit`, `live_demo_remaining`.
`rate_limit_limit` is a number and can be fractional (R15); the others are
integers. A missing or malformed header is `null`.

### Error checks

```json
{"class": "rate_limited", "status": 429, "code": "rate_limited", "retry_after": 120,
 "details_code": null, "field": null, "allowed_values": null, "request_id": "req-1",
 "partial": [{"path": ["items"], "count": 100}]}
```

Only the keys present are checked. `class` is one of `validation`, `auth`,
`forbidden`, `not_found`, `rate_limited`, `server`, `api` (any other status
>= 400), `transport`, `usage` (a caller mistake caught before any I/O). Each
runner maps these to its own classes or predicates. `partial` holds checks on
the merged partial result; `"partial": null` means the error carries none.

### Rows checks

```json
{"count": 300, "lines": {"0": "market_hash_name,variant,...", "1": "AWP | Asiimov (Field-Tested),,,,,USD,30,...", "-1": "..."}}
```

The runner passes the call's result to the SDK's flattener (Go `Rows`, Python
`to_rows`, TypeScript `toRows`), checks the row count, then writes CSV with
the SDK's writer. The CSV text must end with CRLF; with that final CRLF
removed, splitting on `\r\n` (exactly, so a quoted lone LF stays inside its
line) gives `count + 1` lines, and each listed line must match exactly. `codegen/rows_ref.py` is the
reference implementation: `check_conformance.py` recomputes every `rows` case
with it, and `rows_ref.py <ResponseType> <fixture>` prints the expected lines.

### Sleeps

`{"seconds": 3}` is an exact duration; `{"min": 0, "max": 0.5}` is an
inclusive range (full jitter). Runners inject a sleeper that records the
requested durations and returns at once.

### Substitutions

Anywhere in `params`, `responses` and `expect`:

- `{"$items": {"prefix": "Item ", "start": 0, "count": 150, "width": 3}}`
  becomes the list `["Item 000", ..., "Item 149"]` (prefix plus the index in
  decimal, zero-padded to `width`).
- `{"$fixture": {"file": "sales-csfloat-chain-page1.json", "path": ["page", "next_cursor"]}}`
  becomes the value at that path in that fixture.

## Rules

What every case expects. Where the shared design brief is silent, the rule
below is the choice made for phase 1, marked *(chosen)*.

**Requests**

- **R1** Every request sends `Accept-Encoding: gzip`. Operations with `auth:
  bearer` send `Authorization: Bearer <key>`; `GET /health` (`auth: none`)
  sends no `Authorization` *(chosen: matches today's SDKs)*. A request with a
  body sends `Content-Type: application/json`.
- **R2** The key is the explicit one, else `CS2SH_API_KEY`. An empty string is
  unset. No key for an operation that needs one is a `usage` error before any
  I/O *(chosen)*.
- **R3** Unset optional parameters are omitted; an empty list counts as unset.
  The SDK injects no defaults and does no runtime enum validation. The one
  constant it adds is `raw_response:false` on structured live calls (R26).
- **R4** GET query parameters: only those the operation declares; an array
  with `csv` encoding is one key joined with `,`.
- **R5** POST bodies are JSON objects of the set parameters by wire name.

**Item lists and chunking** (operations with `chunking` in the IR)

- **R6** Items are trimmed of Unicode White_Space (the set Go's
  `strings.TrimSpace`, and so the server, trims: not U+FEFF, not U+001C to
  U+001F), empty ones dropped, and duplicates removed keeping
  first-seen order. A list that is empty after this is a `usage` error before
  any I/O.
- **R7** Items are split into chunks of `chunking.size` (100) in order and
  POSTed one after another, with no sleep between chunks; each chunk's body is
  the params with `items` replaced.
- **R8** The merged result takes every top-level field from the first
  successful chunk, merges `items` (R9, R10), and sets `errors` to the
  concatenation, in chunk-index order, of each successful chunk's `errors` and
  each folded chunk's per-item errors *(chosen: ordering)*.
- **R9** `merge: overwrite`: on a key collision the later chunk's entry
  replaces the earlier one.
- **R10** `merge: variants`: on a key collision, if the earlier entry's
  `base_series_field` is empty (missing, null, `[]` or `{}`), every field of
  the earlier entry except `variants` is replaced by the later entry's; then
  `variants` maps are unioned, the earlier entry winning a shared variant key
  *(chosen: earlier wins; the two copies carry the same series in practice)*.
- **R11** A chunk failure folds when it is a 400 with `error:
  "validation_error"` or a 404 with `error: "not_found"`, and either
  `details.errors` is a non-empty array or the message contains `all requested
  items are invalid` (400) / `no requested items found` (404). Its per-item
  errors are `details.errors`, or, when that is absent or empty, one
  synthesized `{item, code, message}` per item of the chunk, with
  `chunking.invalid_code` (400) or `chunking.missing_code` (404) and the
  server message.
- **R12** If no chunk succeeds and at least one folded, the first folded
  chunk's error is raised as an ordinary API error with no partial *(chosen:
  today's behavior; this includes a single-chunk call)*. A non-foldable failure
  stops the loop (later chunks are not sent) and is raised with `partial`:
  the merge of the chunks handled so far, including folded errors, or null
  when no chunk succeeded.
- **R13** The merged result's meta, and a `partial`'s, is that of the last
  chunk that returned 2xx. A folded chunk's 400 or 404 never replaces it, so
  a successful result never reports an error status.

**Transport**

- **R14** A body with `Content-Encoding: gzip` is decompressed, whatever the
  status; any other body is read as is. A 2xx body that fails to decompress or
  is not JSON is a `transport` error and is not retried *(chosen)*.
- **R15** Meta: `request_id` from `X-Request-ID`; `status`; rate limits from
  `X-RateLimit-Limit`, `-Remaining`, `-Reset`; live demo keys from
  `X-Live-Demo-Limit` and `-Remaining`. `X-RateLimit-Limit` is requests per
  minute and can be fractional (`0.5`); the others are integers. Missing or
  malformed is null.

**Retries**

- **R16** Attempts are `1 + max_retries` (default 2 retries). A connection
  failure, a per-attempt timeout, or a status in 408, 429, 500, 502, 503, 504
  is retried for every operation, GET or POST, resending the same request.
  The per-attempt timeout bounds the whole attempt, body read included, in Go
  and TypeScript; Python's (httpx) bounds each phase of an attempt (connect,
  write, each read), so a slow but steady body never times out there.
- **R17** The delay before retry `n` (0 for the first retry) is the
  `Retry-After` value when present and parseable (delta-seconds, or an
  HTTP-date minus now, floored at 0), else uniform in
  `[0, min(8, 0.5 * 2^n)]` seconds.
- **R18** A `Retry-After` above `retry_after_cap_seconds` (default 60) is not
  waited out: the error is raised at once with `retry_after` set. A value equal
  to the cap is waited.
- **R19** When attempts run out, the last failure is raised (a status error
  with its `retry_after`, or a `transport` error).

**Errors**

- **R20** Class by status: 400 `validation`, 401 `auth`, 403 `forbidden`, 404
  `not_found`, 429 `rate_limited`, 5xx `server`, any other status >= 400 `api`.
- **R21** Fields: `status`; `code` is the body's `error` string or null;
  `message` the body's `message` (or a fallback); `request_id` the body's
  `request_id`, else `X-Request-ID`; `details` the raw `details` object or
  null; `details_code` (`details.code`) and `field` (`details.field`);
  `allowed_values` from `details.allowed_values`, else `details.allowed` (the
  history and archive validators send `allowed`, sales and live send
  `allowed_values`); `retry_after` the `Retry-After` header in whole seconds
  (delta-seconds, or an HTTP-date rounded up, past dates 0), or null. The
  header is the only source: the server sets it whenever it also puts
  `retry_after_seconds` in `details`. A non-JSON error body leaves `code` null.

**Responses**

- **R22** Unknown response fields are preserved, unknown response enum values
  parse, and `large_integer` fields keep every digit.
- **R23** Money is never converted: every number passes through as sent.

**Pagination** (operations with `pagination` in the IR: sales and live)

- **R24** `pages` yields the first page, then, while
  `page.next_cursor` is non-null, sends `{"cursor": <next_cursor>}` alone to
  the same path. `iter` yields the rows at `rows_path` of each page in order.
  Both are lazy and do not sleep between pages.
- **R25** A call whose params set `cursor` sends `{"cursor": ...}` alone; every
  other parameter, and the structured variant's `raw_response`, is left out
  *(chosen: the server rejects cursor with any other field)*.

**Live**

- **R26** `live.<market>.<op>` sends the params plus `raw_response:false` and
  returns the structured type; `live.<market>.<op>_raw` sends the params only
  (the server defaults to raw) and returns data untyped;
  `live.<market>.<op>_options` sends the params (`field`, `contains`, context)
  to the `/options` path. An operation whose request takes no `raw_response`
  (`youpin.inspect_links`) has one format: its call sends the params only, and
  it has no `_raw` call.
- **R27** `live.follow({path, body})` POSTs `body` to `path`. For a live data
  path it adds `raw_response:false` (unless the body holds `cursor`, R25, or
  the operation has one format, R26) and
  returns that operation's structured type; for an `/options` path it sends
  the body unchanged and returns the options type. Any other path is a `usage`
  error before any I/O *(chosen)*.
- **R28** `live.capabilities` takes optional `market` and `operation` query
  parameters, one key each.

**Rows and CSV** (the IR `rows` table; declared in `spec/overlay.yaml`)

- **R29** The flattener accepts exactly the response types in the IR `rows`
  table; any other response is a `usage` error. Columns are the table's
  `columns`, in order, for every row (a missing value is null), whatever the
  data holds; unknown wire fields never become columns. Entries: for `root:
  items`, the `items` map sorted by key in Unicode code point order (UTF-8
  byte order; in JavaScript compare code points, not UTF-16 units), each
  item's base entry first with `variant` `""`, then, when `variants` is true,
  its `variants` entries sorted the same way with `variant` set to the key.
  For `root: response`, the response itself is the one entry.
- **R30** From each entry the flattener walks `levels` in order. An `array`
  level gives one child per element, in order. A `fields` level gives one
  child per name in its `keys` whose value is present and not null, in that
  order, and that name is the level's `level_key` column. An empty or missing
  collection at the first level gives the entry no rows; at a deeper level it
  gives one row whose columns from that level down are null. With no levels,
  each entry is one row. A column's value is: `key` the item key, `variant`
  the variant key, `response` the value at `path` in the response, `level`
  the value at `path` in that level's object (level 0 is the entry),
  `level_key` that level's field name.
- **R31** CSV: a header line of the column names, then one line per row, each
  line ending CRLF; no rows gives the header alone. Cells: null is empty;
  strings as is; booleans `true`/`false`; integers in decimal with every
  digit (large integers included); other numbers in their shortest
  round-trip decimal form in plain notation, with no exponent and no trailing
  `.0` (`142.0` is `142`, `1e-7` is `0.0000001`, `-0` is `0`). A cell holding
  a comma, a double quote, CR or LF is quoted, its quotes doubled.
