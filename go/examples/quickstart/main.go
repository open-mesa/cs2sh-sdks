package main

import (
	"context"
	"fmt"
	"os"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
)

func main() {
	key := os.Getenv("CS2SH_API_KEY")
	if key == "" {
		fmt.Println("set CS2SH_API_KEY to run this example")
		return
	}

	client := cs2sh.New(cs2sh.WithAPIKey(key))

	const name = "AK-47 | Redline (Field-Tested)"
	resp, err := client.Prices.Latest(context.Background(), cs2sh.LatestPricesParams{Items: []string{name}})
	if err != nil {
		fmt.Println("error:", err)
		return
	}

	item, ok := resp.Items[name]
	if !ok {
		fmt.Printf("%s: no data in latest cache\n", name)
		return
	}

	fmt.Printf("%s (prices in %s)\n", item.MarketHashName, resp.Currency)
	compareSources := []cs2sh.Source{cs2sh.SourceCSFloat, cs2sh.SourceYoupin, cs2sh.SourceBuff, cs2sh.SourceCSMoney, cs2sh.SourceLISSkins}
	fmt.Printf("  best ask: %s\n", money(cs2sh.BestAsk(item, compareSources...)))
	fmt.Printf("  best bid: %s\n", money(cs2sh.BestBid(item, compareSources...)))
	for _, s := range compareSources {
		fmt.Printf("  %-9s ask: %s\n", s, money(cs2sh.BestAsk(item, s)))
	}
}

func money(p *float64) string {
	if p == nil {
		return "n/a"
	}
	return fmt.Sprintf("%.2f", *p)
}
