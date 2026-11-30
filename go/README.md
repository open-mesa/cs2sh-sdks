# cs2sh for Go

Go module `github.com/open-mesa/cs2sh-sdks/go`, a client for the cs2.sh API at `https://api.cs2.sh`.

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

## Links

- Documentation: https://cs2.sh/docs
- Full docs as text: https://cs2.sh/llms-full.txt
- OpenAPI spec: https://cs2.sh/openapi.yaml
- Changelog: https://github.com/open-mesa/cs2sh-sdks/blob/main/CHANGELOG.md

The live, sales and account routes are not yet in the public API docs.

## License

MIT. See `LICENSE`.
