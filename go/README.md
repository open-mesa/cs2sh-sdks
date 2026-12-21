# cs2sh for Go: client for the cs2.sh CS2 price API

Go module `github.com/open-mesa/cs2sh-sdks/go`, a client for the cs2.sh CS2 skin
price API at `https://api.cs2.sh`, with prices from CSFloat, Buff163, Youpin, Steam, Skinport and C5Game.

## Install

```bash
go get github.com/open-mesa/cs2sh-sdks/go
```

## Quickstart

```go
package main

import (
	"context"
	"fmt"
	"log"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
)

func main() {
	client := cs2sh.New() // reads CS2SH_API_KEY unless cs2sh.WithAPIKey is given

	const name = "AK-47 | Redline (Field-Tested)"
	resp, err := client.Prices.Latest(context.Background(), cs2sh.LatestPricesParams{Items: []string{name}})
	if err != nil {
		log.Fatal(err)
	}
	item, ok := resp.Items[name]
	if !ok {
		log.Fatalf("%s: no data in latest cache", name)
	}
	fmt.Printf("%s (prices in %s)\n", item.MarketHashName, resp.Currency)
	for _, s := range []cs2sh.Source{cs2sh.SourceCSFloat, cs2sh.SourceYoupin, cs2sh.SourceBuff} {
		if ask := cs2sh.BestAsk(item, s); ask != nil {
			fmt.Printf("  %-9s ask: %.2f\n", s, *ask)
		}
	}
}
```

## Examples

- [quickstart](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/quickstart/main.go): the latest ask for one item on CSFloat, Youpin and BUFF
- [price_watch](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/price_watch/main.go): poll the latest prices of a watchlist and print each change
- [price_history_export](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/price_history_export/main.go): OHLC price history and BUFF float and fade history to CSV
- [archive_sales](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/archive_sales/main.go): CSFloat and Steam sale history beside archive prices, to CSV
- [sales_pages](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/sales_pages/main.go): page through recent CSFloat sales of one item, to CSV
- [live_follow](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/live_follow/main.go): a live CSFloat listings call, then its follow-up queries
- [orderbook_depth](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/orderbook_depth/main.go): Steam orderbook snapshots and the latest depth, to CSV
- [doppler_phases](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/doppler_phases/main.go): the latest price of each Doppler phase of one item, to CSV
- [liquidity](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/liquidity/main.go): every item's liquidity, to CSV
- [schema_export](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/schema_export/main.go): the item schema's counts, and its knives to CSV
- [account](https://github.com/open-mesa/cs2sh-sdks/blob/main/go/examples/account/main.go): the calling key's plan, limits and live allowance

## Links

- Documentation: https://cs2.sh/docs
- Docs on GitHub: https://github.com/open-mesa/cs2-price-api
- Full docs as text: https://cs2.sh/llms-full.txt
- OpenAPI spec: https://cs2.sh/openapi.yaml
- Pricing: https://cs2.sh/pricing

Try the API: sign up at https://cs2.sh, open a demo key ticket in the [cs2.sh Discord](https://discord.gg/5AJemzwBtq) and enter the account ID from your dashboard for a free 24-hour demo key that can call every endpoint.

## License

MIT. See `LICENSE`.
