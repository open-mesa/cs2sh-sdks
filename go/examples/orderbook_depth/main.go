package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"time"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
	"github.com/open-mesa/cs2sh-sdks/go/internal/exampleutil"
)

const item = "AK-47 | Redline (Field-Tested)"

const topN = 10

// levelRow is one CSV row built by hand, in the order of the table's columns:
// depth levels are arrays of prices and volumes, which the cs2sh.Rows table
// for this response does not walk.
func levelRow(side string, level int, price float64, volume int64) []any {
	return []any{side, int64(level), price, volume}
}

func main() {
	key := os.Getenv("CS2SH_API_KEY")
	if key == "" {
		fmt.Println("set CS2SH_API_KEY to run this example")
		return
	}

	client := cs2sh.New(cs2sh.WithAPIKey(key))

	now := time.Now().UTC()
	resp, err := client.Market.Steam.History(context.Background(), cs2sh.SteamHistoryParams{
		Items:    []string{item},
		Start:    now.AddDate(0, 0, -2).Format(time.RFC3339), // ~2 days ago, runtime clock
		End:      now.Format(time.RFC3339),
		Interval: cs2sh.SteamInterval1h,
	})
	if err != nil {
		if cs2sh.IsForbidden(err) {
			fmt.Println("steam order-book history requires the Scale plan; upgrade at https://cs2.sh")
			return
		}
		fmt.Println("error:", err)
		return
	}

	it, ok := resp.Items[item]
	if !ok || len(it.Data) == 0 {
		fmt.Printf("%s: no order-book snapshots in the last 2 days\n", item)
		return
	}

	snap := it.Data[len(it.Data)-1]
	depth := snap.Depth

	top := snap.Top
	if top.Ask == nil && len(depth.Asks.Prices) > 0 {
		top.Ask = &depth.Asks.Prices[0]
	}
	if top.Bid == nil && len(depth.Bids.Prices) > 0 {
		top.Bid = &depth.Bids.Prices[0]
	}

	fmt.Printf("%s @ %s (prices in %s)\n", item, snap.Bucket, resp.Currency)
	fmt.Printf("best ask %s (%d sell orders)  best bid %s (%d buy orders)  mid %s  spread %s\n",
		money(top.Ask), cs2sh.Deref(top.AskVolume),
		money(top.Bid), cs2sh.Deref(top.BidVolume),
		money(top.Mid()), money(top.Spread()))

	fmt.Printf("\n%-6s %-6s %10s %10s\n", "side", "level", "price", "volume")
	table := &cs2sh.Table{Columns: []string{"side", "level", "price", "volume"}}
	for i := 0; i < topN && i < len(depth.Bids.Prices); i++ {
		fmt.Printf("%-6s %-6d %10.2f %10d\n", "bid", i+1, depth.Bids.Prices[i], depth.Bids.Volumes[i])
		table.Rows = append(table.Rows, levelRow("bid", i+1, depth.Bids.Prices[i], depth.Bids.Volumes[i]))
	}
	for i := 0; i < topN && i < len(depth.Asks.Prices); i++ {
		fmt.Printf("%-6s %-6d %10.2f %10d\n", "ask", i+1, depth.Asks.Prices[i], depth.Asks.Volumes[i])
		table.Rows = append(table.Rows, levelRow("ask", i+1, depth.Asks.Prices[i], depth.Asks.Volumes[i]))
	}

	out, err := exampleutil.OutputPath("orderbook_depth.csv")
	if err != nil {
		fmt.Println("output path:", err)
		return
	}
	f, err := os.Create(out)
	if err != nil {
		fmt.Println("write csv:", err)
		return
	}
	if err := table.WriteCSV(f); err != nil {
		f.Close()
		fmt.Println("write csv:", err)
		return
	}
	if err := f.Close(); err != nil {
		fmt.Println("write csv:", err)
		return
	}
	abs, _ := filepath.Abs(out)
	fmt.Println("\nwrote", abs)
}

func money(p *float64) string {
	if p == nil {
		return "n/a"
	}
	return fmt.Sprintf("%.2f", *p)
}
