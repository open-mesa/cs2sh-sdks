package cs2sh_test

import (
	"context"
	"errors"
	"fmt"
	"log"
	"os"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
)

// These Example functions deliberately omit the "// Output:" trailer, so `go
// test` compiles them but never executes them. That keeps the examples honest
// (they must always compile against the real public surface) while avoiding any
// live network calls during testing.

// ExampleNew constructs a client and checks the public, unauthenticated health
// endpoint. Every other method needs an API key, from WithAPIKey or the
// CS2SH_API_KEY environment variable.
func ExampleNew() {
	client := cs2sh.New() // no API key needed for /health

	health, err := client.Health(context.Background())
	if err != nil {
		log.Fatalf("fetch health: %v", err)
	}

	fmt.Printf("overall status: %s\n", health.Status)
	for source, h := range health.Sources {
		fmt.Printf("%s: %s\n", source, h.Status)
	}
}

// ExamplePricesResource_Latest fetches current prices for a single item and
// reads the best ask and bid across marketplaces with the bundled helpers.
func ExamplePricesResource_Latest() {
	client := cs2sh.New(cs2sh.WithAPIKey("cs2_your_api_key"))

	const name = "AK-47 | Redline (Field-Tested)"

	// Latest needs at least one usable item name (an empty Items list returns
	// an error wrapping ErrUsage before any request); the full all-items dump
	// is LatestAll. Lists longer than 100 items are auto-chunked. Currency is
	// optional and the server applies its default when it is unset.
	resp, err := client.Prices.Latest(context.Background(), cs2sh.LatestPricesParams{
		Items:    []string{name},
		Currency: cs2sh.CurrencyEUR,
	})
	if err != nil {
		log.Fatalf("fetch latest prices: %v", err)
	}

	item, ok := resp.Items[name]
	if !ok {
		fmt.Println("item not present in the latest cache")
		return
	}

	// Every price is in resp.Currency.
	if ask := cs2sh.BestAsk(item); ask != nil {
		fmt.Printf("best ask for %s: %.2f %s\n", name, *ask, resp.Currency)
	}
	// Restricted to a single source's ask.
	if ask := cs2sh.BestAsk(item, cs2sh.SourceCSFloat); ask != nil {
		fmt.Printf("csfloat ask for %s: %.2f %s\n", name, *ask, resp.Currency)
	}
	// BestBid ignores skinport, which is ask-only.
	if bid := cs2sh.BestBid(item); bid != nil {
		fmt.Printf("best bid for %s: %.2f %s\n", name, *bid, resp.Currency)
	}
}

// ExamplePricesResource_History pulls OHLC price history for an item over a
// date range, restricted to a couple of sources at an hourly interval, and
// writes it as CSV.
func ExamplePricesResource_History() {
	client := cs2sh.New(cs2sh.WithAPIKey("cs2_your_api_key"))

	resp, err := client.Prices.History(context.Background(), cs2sh.PricesHistoryParams{
		Items:    []string{"AK-47 | Redline (Field-Tested)"},
		Start:    "2026-01-01",
		End:      "2026-01-08",
		Sources:  []cs2sh.Source{cs2sh.SourceBuff, cs2sh.SourceCSFloat},
		Interval: cs2sh.PricesInterval1h,
	})
	if err != nil {
		log.Fatalf("fetch price history: %v", err)
	}

	// The server normalizes start and end to the interval; read the effective
	// bounds back from the response.
	fmt.Printf("range %s to %s (interval %s)\n", resp.Start, resp.End, resp.Interval)

	table, err := cs2sh.Rows(resp) // one row per item, variant, and bucket
	if err != nil {
		log.Fatal(err)
	}
	if err := table.WriteCSV(os.Stdout); err != nil {
		log.Fatal(err)
	}
}

// ExampleBestAsk reads the lowest ask across the default sources, then across a
// restricted source set. Item and Variant both satisfy PriceCarrier, so the
// same helper works on Doppler phases and Case Hardened tiers.
func ExampleBestAsk() {
	item := cs2sh.Item{
		MarketHashName: "AK-47 | Redline (Field-Tested)",
		Buff:           &cs2sh.BuffSourcePrice{Ask: ptr(80.10)},
		CSFloat:        &cs2sh.CSFloatSourcePrice{Ask: ptr(79.50)},
	}

	if ask := cs2sh.BestAsk(item); ask != nil {
		fmt.Printf("best ask: %.2f\n", *ask) // csfloat's 79.50 wins
	}
	if ask := cs2sh.BestAsk(item, cs2sh.SourceBuff); ask != nil {
		fmt.Printf("buff ask: %.2f\n", *ask)
	}
	// The entry form also reports which source won and its timestamps.
	if e := item.BestAskEntry(); e != nil {
		fmt.Printf("winner: %s at %.2f\n", e.Source, e.Price)
	}
}

// ptr is a tiny helper for building nullable example fields.
func ptr[T any](v T) *T { return &v }

// ExampleAsAPIError shows mapping an HTTP error to *cs2sh.APIError, then
// narrowing it with a predicate. A key whose plan does not include an
// endpoint receives HTTP 403.
func ExampleAsAPIError() {
	client := cs2sh.New(cs2sh.WithAPIKey("demo_trial_key"))

	_, err := client.Prices.History(context.Background(), cs2sh.PricesHistoryParams{
		Items: []string{"AK-47 | Redline (Field-Tested)"},
		Start: "2026-01-01",
	})
	switch {
	case err == nil:
	case errors.Is(err, cs2sh.ErrUsage):
		fmt.Println("caller mistake, nothing was sent:", err)
	case cs2sh.IsForbidden(err):
		apiErr, _ := cs2sh.AsAPIError(err)
		fmt.Printf("API error %d (%s): %s\n", apiErr.Status, apiErr.Code, apiErr.Message)
	}
}

// ExampleClient_Account reads what the key itself may call.
func ExampleClient_Account() {
	client := cs2sh.New() // reads CS2SH_API_KEY

	acct, err := client.Account(context.Background())
	if err != nil {
		log.Fatal(err)
	}
	fmt.Printf("plan %s, key type %s\n", acct.Plan, acct.Key.Type)
	for _, ep := range acct.Endpoints {
		fmt.Printf("%-4s %-40s available=%t\n", ep.Method, ep.Path, ep.Available)
	}
}

// ExampleSalesResource_CSFloatIter walks every sale in a window, page by page,
// without handling cursors by hand.
func ExampleSalesResource_CSFloatIter() {
	client := cs2sh.New()

	params := cs2sh.SalesParams{
		MarketHashName: "AK-47 | Redline (Field-Tested)",
		Start:          "2026-10-01",
		End:            "2026-10-02",
	}
	for sale, err := range client.Sales.CSFloatIter(context.Background(), params) {
		if err != nil {
			log.Fatal(err)
		}
		fmt.Println(sale.Time, cs2sh.Deref(sale.Price))
	}
}

// ExampleLiveResource_Follow makes one structured live call, then follows the
// first listing's detail query to its own operation.
func ExampleLiveResource_Follow() {
	client := cs2sh.New()
	ctx := context.Background()

	page, err := client.Live.CSFloat.Listings(ctx, cs2sh.LiveCSFloatListingsParams{
		MarketHashName: cs2sh.One("AK-47 | Redline (Field-Tested)"),
	})
	if err != nil {
		log.Fatal(err)
	}
	for _, l := range page.Data.Listings {
		if l.DetailQuery == nil {
			continue
		}
		res, err := client.Live.Follow(ctx, *l.DetailQuery)
		if err != nil {
			log.Fatal(err)
		}
		if detail, ok := res.(*cs2sh.LiveListingDetailResponse); ok {
			fmt.Println("detail for", cs2sh.Deref(l.ID), detail.Market)
		}
		break
	}
}
