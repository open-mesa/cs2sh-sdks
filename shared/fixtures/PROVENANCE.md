# Fixture provenance

Every file here is a real response body, byte for byte as the server wrote it
(decompressed), never hand-authored JSON. `spec/overlay.yaml` (`fixtures`)
names the operation each file answers, and `codegen/check_fixtures.py`
validates it against that operation's IR response type. After adding or
refreshing a file, run `python3 shared/sync_fixtures.py` to copy it into the
three SDKs.

## Public routes: captured from api.cs2.sh

Captured from the production API with a live key. Whole-market GETs were
trimmed to a few items.

| File | Operation | Response time (UTC) |
| --- | --- | --- |
| `archive-buff.json` | `archive.buff` | 2026-11-30T18:38:01Z |
| `archive-csfloat.default.json` | `archive.csfloat` | 2026-06-15T02:21:05Z |
| `archive-history-1d.default.json` | `archive.history` | 2026-06-15T02:21:08Z |
| `archive-steam-1d.json` | `archive.steam` | 2026-11-30T18:34:43Z |
| `archive-steam-1h.json` | `archive.steam` | 2026-06-15T03:38:31Z |
| `archive-youpin.json` | `archive.youpin` | 2026-11-30T18:37:56Z |
| `fx.json` | `fx` | updated_at 2026-11-30T18:00:01Z |
| `health.json` | `health` | last_refreshed_at 2026-07-26T21:01:45Z |
| `history-1d.json` | `prices.history` | 2026-07-26T21:02:07Z |
| `latest-prices-eur.json` | `prices.latest` | 2026-11-30T18:34:31Z |
| `latest-prices-partial.json` | `prices.latest` | 2026-11-30T18:34:41Z |
| `latest-prices.json` | `prices.latest` | 2026-07-26T21:01:44Z |
| `liquidity-items.json` | `liquidity.items` | 2026-06-08T14:40:39Z |
| `market-buff-history-1d.json` | `market.buff.history` | 2026-11-30T18:37:56Z |
| `market-buff-latest.json` | `market.buff.latest` | 2026-05-19T22:25:59Z |
| `market-csfloat-history-1d.json` | `market.csfloat.history` | 2026-11-30T18:37:56Z |
| `market-csfloat-latest.json` | `market.csfloat.latest` | 2026-11-30T18:34:25Z |
| `schema.json` | `schema` | generated_at 2026-11-23T22:50:55Z |
| `steam-history-1d.json` | `market.steam.history` | 2026-06-15T03:38:31Z |
| `steam-latest.json` | `market.steam.latest` | 2026-06-15T03:38:31Z |

## Unreleased routes: captured from the server's handlers (2026-11-30)

`GET /v1/account`, `POST /v1/sales/*` and the live routes were not deployed at
capture time, so these were captured by driving the server's real handlers
offline. No real marketplace and no real account was contacted.

### Live

The full customer request path, with recorded marketplace payloads answering
in place of the marketplaces.

| File | Request |
| --- | --- |
| `live-csfloat-listings-raw.json` | `POST /v1/live/csfloat/listings {"filters":{"weapon":["AK-47","M4A1-S"]},"raw_response":true}` |
| `live-csfloat-listings.json` | same body, `"raw_response":false` |
| `live-csfloat-listings-page2.json` | `{"cursor":<next_cursor of live-csfloat-listings.json>}` |
| `live-csfloat-listing-detail.json` | `POST /v1/live/csfloat/listing_detail {"listing":{"listing_id":"941505274034916350"},"raw_response":false}` |
| `live-csfloat-listings-options.json` | `POST /v1/live/csfloat/listings/options {"field":"listing_type"}` |
| `live-steam-buy-orders-raw.json` | `POST /v1/live/steam/buy_orders {"market_hash_name":"AK-47 \| Redline (Field-Tested)","raw_response":true}` |
| `live-steam-buy-orders.json` | same body, `"raw_response":false` |
| `live-youpin-listings-raw.json` | `POST /v1/live/youpin/listings {"item_id":"1537","raw_response":true}` |
| `live-youpin-listings.json` | same body, `"raw_response":false` |
| `live-youpin-inspect-links.json` | `POST /v1/live/youpin/inspect_links {"listing_ids":["2124180122","2186606046","2197794374"]}` |
| `live-csmoney-listings.json` (2026-12-20) | `POST /v1/live/csmoney/listings {"search":"Redline","raw_response":false}` |
| `live-csmoney-listing-detail.json` (2026-12-20) | `POST /v1/live/csmoney/listing_detail {"listing":{"listing_id":"91267885"},"raw_response":false}` |
| `live-csmoney-bot-listings.json` (2026-12-20) | `POST /v1/live/csmoney/bot_listings {"filters":{"trade_locked":true,"trade_lock_days":[7,8]},"sort":{"field":"price"},"raw_response":false}` |
| `live-csmoney-bot-listing-detail.json` (2026-12-20) | `POST /v1/live/csmoney/bot_listing_detail {"listing":{"listing_id":"54892901412"},"raw_response":false}` |
| `live-csmoney-bot-overstock.json` (2026-12-20) | `POST /v1/live/csmoney/bot_overstock {"market_hash_name":"Sticker \| biguzera \| Budapest 2025","raw_response":false}` |
| `live-capabilities-csfloat-listings.json` | `GET /v1/live/capabilities?market=csfloat&operation=listings` |

Cursors in these files are signed with an offline key and expired 15 minutes
after capture; they are only ever echoed back to a mock.

### Sales

The real sales handler (validation, row assembly, currency, page building,
cursor signing, JSON), with stored sales rows standing in for the database
and the clock fixed at 2026-11-30T12:00:00Z.

| File | Request | Rows |
| --- | --- | --- |
| `sales-csfloat.json` | `POST /v1/sales/csfloat {"market_hash_name":"AK-47 \| Aphrodite (Field-Tested)","start":"2026-10-04","end":"2026-10-07"}` | the 4 real stored observations of that item |
| `sales-csfloat-chain-page1.json` | `POST /v1/sales/csfloat {"market_hash_name":"A","start":"2026-10-01","end":"2026-11-02"}` | 150 synthetic rows (below) |
| `sales-csfloat-chain-page2.json` | `{"cursor":<next_cursor of page 1>}` | the same rows |

No captured item had more than 100 stored sales, so a page with
`next_cursor` cannot be built from real rows. The two-page chain uses
generated rows: item `A`, sale ids `0150` down to `0001`, one minute apart,
price `(1000 - i) / 100`, and no item attributes, so every item attribute is
null. The rows are synthetic; the response around them (page object, cursor,
envelope) is the handler's own.

### Account

The real account handler, with the production route list, the default rate
limits, and the live launch policy.

| File | Key |
| --- | --- |
| `account-scale.json` | a paid `scale` key, standard rate-limit class |
| `account-demo.json` | a `DEMO` trial key expiring 2026-12-03T08:00:00Z |

`live[*].resets_at` is the capture's wall clock, rounded up to a second.

## Marketplace prices and Steam rates (2026-12-29 UTC)

- `latest-csmoney.json` and `history-csmoney.json` are responses from
  `api.cs2.sh` for `AK-47 | Redline (Field-Tested)` with `sources` set to
  `["csmoney", "csmoney_trade"]`. History uses `1d` from 2026-12-26 to 2026-12-27.
- `fx-steam.json` and `fx-steam-history.json` are the responses from
  `GET /v1/fx/steam` and `POST /v1/fx/steam/history`. History requests
  2026-12-26 through 2026-12-28.
- `latest-lisskins.json` and `history-lisskins.json` are local API handler
  responses for the same Redline and `★ Bayonet | Doppler (Factory New)`.
  The LIS-SKINS price list supplies the base item and Phase 2 listing counts
  and asks. The observation is fixed at 2026-12-28 12:00 UTC. History covers
  the next five minutes in one `5m` bucket.
