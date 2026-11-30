package main

import (
	"context"
	"fmt"
	"os"
	"time"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
	"github.com/open-mesa/cs2sh-sdks/go/internal/exampleutil"
)

func main() {
	key := os.Getenv("CS2SH_API_KEY")
	if key == "" {
		fmt.Println("set CS2SH_API_KEY to run this example")
		return
	}

	interval := 60 * time.Second
	if v := os.Getenv("CS2SH_WATCH_INTERVAL"); v != "" {
		d, err := time.ParseDuration(v)
		if err != nil || d <= 0 {
			fmt.Printf("invalid CS2SH_WATCH_INTERVAL %q (want a Go duration like 30s)\n", v)
			return
		}
		interval = d
	}

	client := cs2sh.New(cs2sh.WithAPIKey(key))
	ctx := context.Background()
	maxIterations := exampleutil.WatchIterations()
	compareSources := []cs2sh.Source{cs2sh.SourceCSFloat, cs2sh.SourceYoupin, cs2sh.SourceBuff}

	watchlist := []string{
		"AK-47 | Redline (Field-Tested)",
		"AWP | Asiimov (Field-Tested)",
		"Desert Eagle | Blaze (Factory New)",
		"USP-S | Kill Confirmed (Minimal Wear)",
	}

	params := cs2sh.LatestPricesParams{Items: watchlist}
	first, err := client.Prices.Latest(ctx, params)
	if err != nil {
		fmt.Println("error:", err)
		return
	}
	if maxIterations > 0 {
		fmt.Printf("watching %d items every %s for %d poll(s) (%d in latest cache)\n", len(watchlist), interval, maxIterations, len(first.Items))
	} else {
		fmt.Printf("watching %d items every %s (%d in latest cache)\n", len(watchlist), interval, len(first.Items))
	}

	// The watch compares each item's best ask across compareSources between
	// polls. A nil entry means the item had no ask (or was not in the cache).
	bestAsks := func(resp *cs2sh.LatestPricesResponse) map[string]*cs2sh.PriceEntry {
		out := make(map[string]*cs2sh.PriceEntry, len(watchlist))
		for _, name := range watchlist {
			if item, ok := resp.Items[name]; ok {
				out[name] = item.BestAskEntry(compareSources...)
			}
		}
		return out
	}
	prev := bestAsks(first)

	for iteration := 0; maxIterations == 0 || iteration < maxIterations; iteration++ {
		time.Sleep(interval)

		resp, err := client.Prices.Latest(ctx, params)
		if err != nil {
			fmt.Println("error:", err)
			continue
		}
		next := bestAsks(resp)
		stamp := time.Now().UTC().Format(time.RFC3339)
		changes := 0
		for _, name := range watchlist {
			before, after := prev[name], next[name]
			if sameAsk(before, after) {
				continue
			}
			changes++
			if after == nil {
				fmt.Printf("%s changed  %-38s no asks\n", stamp, name)
				continue
			}
			fmt.Printf("%s changed  %-38s best ask %.2f %s on %s (collected %s)\n",
				stamp, name, after.Price, resp.Currency, after.Source, after.CollectedAt)
		}
		if changes == 0 {
			fmt.Printf("%s no changes\n", stamp)
		}
		prev = next
	}
}

// sameAsk reports whether two best-ask entries name the same source, price,
// and collection time.
func sameAsk(a, b *cs2sh.PriceEntry) bool {
	if a == nil || b == nil {
		return a == b
	}
	return *a == *b
}
