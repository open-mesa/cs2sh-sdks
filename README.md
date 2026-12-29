# cs2.sh SDKs: CS2 price API for Python, TypeScript and Go

[![PyPI](https://img.shields.io/pypi/v/cs2sh)](https://pypi.org/project/cs2sh/)
[![npm](https://img.shields.io/npm/v/%40cs2sh%2Fclient)](https://www.npmjs.com/package/@cs2sh/client)
[![Go Reference](https://pkg.go.dev/badge/github.com/open-mesa/cs2sh-sdks/go.svg)](https://pkg.go.dev/github.com/open-mesa/cs2sh-sdks/go)
[![ci](https://github.com/open-mesa/cs2sh-sdks/actions/workflows/ci.yml/badge.svg)](https://github.com/open-mesa/cs2sh-sdks/actions/workflows/ci.yml)

Clients for the cs2.sh CS2 skin price API (`https://api.cs2.sh`), with prices
from Youpin, BUFF, CSFloat, Steam, Skinport, C5Game, CS.MONEY, and LIS-SKINS.

| Language | Install | Package |
| --- | --- | --- |
| Go | `go get github.com/open-mesa/cs2sh-sdks/go` | [go/](go/README.md) |
| Python | `pip install cs2sh` | [python/](python/README.md) |
| TypeScript | `npm install @cs2sh/client` | [typescript/](typescript/README.md) |

All three read your API key from the `CS2SH_API_KEY` environment variable
unless you pass one.

## Quickstart

Python:

```python
from cs2sh import Client, best_ask

with Client() as client:
    resp = client.prices.latest(["AK-47 | Redline (Field-Tested)"])
    for name, item in resp.items.items():
        print(name, best_ask(item, "csfloat"))
```

TypeScript:

```ts
import { Client, bestAsk } from "@cs2sh/client";

const client = new Client();
const resp = await client.prices.latest({ items: ["AK-47 | Redline (Field-Tested)"] });
for (const [name, item] of Object.entries(resp.items)) {
  console.log(name, bestAsk(item, "csfloat"));
}
```

Go:

```go
client := cs2sh.New()
resp, err := client.Prices.Latest(context.Background(), cs2sh.LatestPricesParams{
	Items: []string{"AK-47 | Redline (Field-Tested)"},
})
if err != nil {
	log.Fatal(err)
}
for name, item := range resp.Items {
	if ask := cs2sh.BestAsk(item, cs2sh.SourceCSFloat); ask != nil {
		fmt.Println(name, *ask)
	}
}
```

## What the API returns

The calls are named as in Python. TypeScript and Go use the same names in
their own casing.

| Data | SDK call | Docs |
| --- | --- | --- |
| Ask and bid prices on all supported marketplaces | `prices.latest` | [prices-latest](https://cs2.sh/docs/prices-latest) |
| OHLC price history at 5m, 30m, 1h and 1d intervals | `prices.history` | [prices-history](https://cs2.sh/docs/prices-history) |
| Long-term prices, volumes and item supply | `archive.history` | [archive-history](https://cs2.sh/docs/archive-history) |
| Item sale history on Youpin, BUFF, CSFloat and Steam | `archive.youpin`, `archive.buff`, `archive.csfloat`, `archive.steam` | [sale-history](https://cs2.sh/docs/sale-history) |
| Individual CSFloat sales with float, paint seed and stickers | `sales.csfloat` | [individual-sales](https://cs2.sh/docs/individual-sales) |
| Live listings, buy orders, search and stores on Youpin, CSFloat and Steam | `live.youpin`, `live.csfloat`, `live.steam` | [live-overview](https://cs2.sh/docs/live-overview) |
| CS.MONEY Market listings, trade bot inventory, listing details, and trade-in status | `live.csmoney` | [live-csmoney](https://cs2.sh/docs/live-csmoney) |
| BUFF prices by float and fade range | `market.buff.latest`, `market.buff.history` | [buff-float-latest](https://cs2.sh/docs/buff-float-latest) |
| CSFloat buy-order books | `market.csfloat.latest`, `market.csfloat.history` | [csfloat-orderbook-latest](https://cs2.sh/docs/csfloat-orderbook-latest) |
| Full-depth Steam orderbooks | `market.steam.latest`, `market.steam.history` | [steam-orderbook-latest](https://cs2.sh/docs/steam-orderbook-latest) |
| Every CS2 item with wears, variants and marketplace ids | `schema` | [schema](https://cs2.sh/docs/schema) |
| Item liquidity and estimated sale times | `liquidity.items` | [liquidity-items](https://cs2.sh/docs/liquidity-items) |
| Exchange rates used for currency conversion | `fx` | [fx](https://cs2.sh/docs/fx) |
| Current and historical Steam exchange rates | `steam_fx`, `steam_fx_history` | [fx-steam](https://cs2.sh/docs/fx-steam) |
| Your key's plan and limits | `account` | [account](https://cs2.sh/docs/account) |

## Marketplace prices

`prices.latest` and `prices.history` accept these source IDs for items and variants.

| Source | Ask | Bid |
| --- | --- | --- |
| `csmoney` | Lowest Market listing | Instant Sell price |
| `csmoney_trade` | Lowest trade bot listing | Trade-in value |
| `lisskins` | Lowest listing | None |

`ask_volume` is the listing count. CS.MONEY Trade prices use trade balance.
The best ask and bid helpers exclude `csmoney_trade` unless you select it explicitly.

## Examples

| Example | What it does | | | |
| --- | --- | --- | --- | --- |
| `quickstart` | The latest ask for one item on CSFloat, Youpin, BUFF, CS.MONEY, and LIS-SKINS | [Python](python/examples/quickstart.py) | [TypeScript](typescript/examples/quickstart.ts) | [Go](go/examples/quickstart/main.go) |
| `price_watch` | Poll the latest prices of a watchlist and print each change | [Python](python/examples/price_watch.py) | [TypeScript](typescript/examples/price_watch.ts) | [Go](go/examples/price_watch/main.go) |
| `price_history_export` | OHLC price history and BUFF float and fade history to CSV | [Python](python/examples/price_history_export.py) | [TypeScript](typescript/examples/price_history_export.ts) | [Go](go/examples/price_history_export/main.go) |
| `archive_sales` | CSFloat and Steam sale history beside archive prices, to CSV | [Python](python/examples/archive_sales.py) | [TypeScript](typescript/examples/archive_sales.ts) | [Go](go/examples/archive_sales/main.go) |
| `sales_pages` | Page through recent CSFloat sales of one item, to CSV | [Python](python/examples/sales_pages.py) | [TypeScript](typescript/examples/sales_pages.ts) | [Go](go/examples/sales_pages/main.go) |
| `live_follow` | A live CSFloat listings call, then its follow-up queries | [Python](python/examples/live_follow.py) | [TypeScript](typescript/examples/live_follow.ts) | [Go](go/examples/live_follow/main.go) |
| `orderbook_depth` | Steam orderbook snapshots and the latest depth, to CSV | [Python](python/examples/orderbook_depth.py) | [TypeScript](typescript/examples/orderbook_depth.ts) | [Go](go/examples/orderbook_depth/main.go) |
| `doppler_phases` | The latest price of each Doppler phase of one item, to CSV | [Python](python/examples/doppler_phases.py) | [TypeScript](typescript/examples/doppler_phases.ts) | [Go](go/examples/doppler_phases/main.go) |
| `liquidity` | Every item's liquidity, to CSV | [Python](python/examples/liquidity.py) | [TypeScript](typescript/examples/liquidity.ts) | [Go](go/examples/liquidity/main.go) |
| `schema_export` | The item schema's counts, and its knives to CSV | [Python](python/examples/schema_export.py) | [TypeScript](typescript/examples/schema_export.ts) | [Go](go/examples/schema_export/main.go) |
| `account` | The calling key's plan, limits and live allowance | [Python](python/examples/account.py) | [TypeScript](typescript/examples/account.ts) | [Go](go/examples/account/main.go) |

## Links

- Documentation: https://cs2.sh/docs
- Docs on GitHub: https://github.com/open-mesa/cs2-price-api
- Full docs as text: https://cs2.sh/llms-full.txt
- OpenAPI spec: https://cs2.sh/openapi.yaml
- Docs MCP server: https://cs2.sh/mcp [![mcptry](https://mcptry.com/badge/sh.cs2/docs)](https://mcptry.com/servers/sh.cs2/docs)
- Pricing: https://cs2.sh/pricing

Try the API: sign up at https://cs2.sh, open a demo key ticket in the [cs2.sh Discord](https://discord.gg/5AJemzwBtq) and enter the account ID from your dashboard for a free 24-hour demo key that can call every endpoint.

## License

MIT. See [LICENSE](LICENSE).
