package main

import (
	"context"
	"fmt"
	"os"
	"strings"
	"time"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
)

const (
	item    = "AK-47 | Redline (Field-Tested)"
	doppler = "★ Karambit | Doppler (Factory New)"
)

func main() {
	if os.Getenv("CS2SH_API_KEY") == "" {
		fmt.Fprintln(os.Stderr, "CS2SH_API_KEY is required")
		os.Exit(1)
	}

	ctx := context.Background()
	client := cs2sh.New(
		cs2sh.WithAPIKey(os.Getenv("CS2SH_API_KEY")),
		cs2sh.WithRequestsPerSecond(2),
	)
	allowPlanGated := os.Getenv("CS2SH_ALLOW_PLAN_GATED") == "1"
	largeDumps := os.Getenv("CS2SH_E2E_LARGE_DUMPS") != "0"
	chunking := os.Getenv("CS2SH_E2E_CHUNKING") != "0"

	var schema *cs2sh.SchemaResponse
	must(step("health", allowPlanGated, false, func() error {
		health, err := cs2sh.New().Health(ctx)
		if err != nil {
			return err
		}
		if health.Status == "" {
			return fmt.Errorf("health response missing status")
		}
		return nil
	}))
	must(step("schema", allowPlanGated, false, func() error {
		var err error
		schema, err = client.Schema(ctx)
		if err != nil {
			return err
		}
		if schema.SchemaVersion == "" || len(schema.Items) == 0 {
			return fmt.Errorf("schema response missing catalog")
		}
		sticker, ok := schema.Items["Sticker | 00 Nation (Glitter) | Rio 2022"]
		if ok && sticker.IDs != nil && sticker.IDs.C5game != nil && *sticker.IDs.C5game != 1057744043233132544 {
			return fmt.Errorf("c5game id lost precision: %d", *sticker.IDs.C5game)
		}
		return nil
	}))

	count := 12
	if chunking {
		count = 125
	}
	names := pickRegularNames(schema, count)
	selectedItem := item
	if _, ok := schema.Items[selectedItem]; !ok {
		selectedItem = names[0]
	}
	selectedDoppler := doppler
	if _, ok := schema.Items[selectedDoppler]; !ok {
		selectedDoppler = selectedItem
	}
	start := daysAgo(7)
	archiveStart := daysAgo(30)
	steamArchiveStart := daysAgo(365)

	must(step("fx", allowPlanGated, false, func() error {
		resp, err := client.FX(ctx)
		if err != nil {
			return err
		}
		if resp.Base != string(cs2sh.CurrencyUSD) || resp.Rates[string(cs2sh.CurrencyEUR)] <= 0 {
			return fmt.Errorf("fx response missing base or EUR rate: base=%q", resp.Base)
		}
		return nil
	}))

	must(step("prices.latest filtered", allowPlanGated, false, func() error {
		resp, err := client.Prices.Latest(ctx, cs2sh.LatestPricesParams{Items: []string{selectedItem, selectedDoppler}})
		if err != nil {
			return err
		}
		if _, ok := resp.Items[selectedItem]; !ok {
			return fmt.Errorf("filtered latest missing requested item")
		}
		return nil
	}))

	must(step("prices.latest currency+sources", allowPlanGated, false, func() error {
		resp, err := client.Prices.Latest(ctx, cs2sh.LatestPricesParams{
			Items:    []string{selectedItem},
			Sources:  []cs2sh.Source{cs2sh.SourceBuff, cs2sh.SourceSteam},
			Currency: cs2sh.CurrencyEUR,
		})
		if err != nil {
			return err
		}
		if resp.Currency != string(cs2sh.CurrencyEUR) {
			return fmt.Errorf("latest currency = %q, want EUR", resp.Currency)
		}
		for name, it := range resp.Items {
			if it.Youpin != nil || it.CSFloat != nil || it.Skinport != nil || it.C5game != nil {
				return fmt.Errorf("%s carries a source outside sources=buff,steam", name)
			}
		}
		return nil
	}))

	if chunking {
		must(step("prices.latest chunked", allowPlanGated, false, func() error {
			resp, err := client.Prices.Latest(ctx, cs2sh.LatestPricesParams{Items: names})
			if err != nil {
				return err
			}
			if len(resp.Items) == 0 && len(resp.Errors) == 0 {
				return fmt.Errorf("chunked latest returned no items and no errors")
			}
			return nil
		}))
	}

	if largeDumps {
		must(step("prices.latestAll currency+sources", allowPlanGated, false, func() error {
			// GET query seam: a comma-joined sources key plus currency.
			resp, err := client.Prices.LatestAll(ctx, cs2sh.LatestAllParams{
				Sources:  []cs2sh.Source{cs2sh.SourceBuff, cs2sh.SourceYoupin},
				Currency: cs2sh.CurrencyEUR,
			})
			if err != nil {
				return err
			}
			if len(resp.Items) == 0 || resp.Currency != string(cs2sh.CurrencyEUR) {
				return fmt.Errorf("latestAll returned %d items in %q", len(resp.Items), resp.Currency)
			}
			for name, it := range resp.Items {
				if it.Steam != nil || it.CSFloat != nil || it.Skinport != nil || it.C5game != nil {
					return fmt.Errorf("%s carries a source outside sources=buff,youpin", name)
				}
			}
			return nil
		}))
		must(step("market.steam.latest", allowPlanGated, false, func() error {
			resp, err := client.Market.Steam.Latest(ctx, cs2sh.MarketLatestParams{})
			if err != nil {
				return err
			}
			if len(resp.Items) == 0 {
				return fmt.Errorf("steam latest returned no items")
			}
			return nil
		}))
	}

	must(step("market.buff.latest", allowPlanGated, false, func() error {
		resp, err := client.Market.Buff.Latest(ctx, cs2sh.MarketLatestParams{})
		if err != nil {
			return err
		}
		if len(resp.Items) == 0 {
			return fmt.Errorf("buff latest returned no items")
		}
		return nil
	}))

	must(step("prices.history", allowPlanGated, true, func() error {
		_, err := client.Prices.History(ctx, cs2sh.PricesHistoryParams{
			Items:    []string{selectedItem},
			Start:    start,
			Interval: cs2sh.PricesInterval1d,
		})
		return err
	}))
	must(step("market.buff.history", allowPlanGated, true, func() error {
		_, err := client.Market.Buff.History(ctx, cs2sh.BuffHistoryParams{
			Items:    []string{selectedDoppler},
			Start:    start,
			Interval: cs2sh.BuffInterval1d,
		})
		return err
	}))
	must(step("market.steam.history", allowPlanGated, true, func() error {
		_, err := client.Market.Steam.History(ctx, cs2sh.SteamHistoryParams{
			Items:    []string{selectedItem},
			Start:    start,
			Interval: cs2sh.SteamInterval1d,
		})
		return err
	}))
	must(step("liquidity.items", allowPlanGated, true, func() error {
		resp, err := client.Liquidity.Items(ctx)
		if err != nil {
			return err
		}
		if resp.RunDate == "" || len(resp.Items) == 0 {
			return fmt.Errorf("liquidity response missing data")
		}
		return nil
	}))
	must(step("archive.history", allowPlanGated, true, func() error {
		_, err := client.Archive.History(ctx, cs2sh.ArchiveHistoryParams{
			Items:    []string{selectedItem},
			Start:    archiveStart,
			Interval: cs2sh.ArchiveInterval1d,
		})
		return err
	}))
	must(step("archive.csfloat", allowPlanGated, true, func() error {
		_, err := client.Archive.CSFloat(ctx, cs2sh.ArchiveCSFloatParams{
			Items: []string{selectedItem},
			Start: archiveStart,
		})
		return err
	}))
	must(step("archive.steam", allowPlanGated, true, func() error {
		_, err := client.Archive.Steam(ctx, cs2sh.ArchiveSteamParams{
			Items:    []string{selectedItem},
			Start:    steamArchiveStart,
			Interval: cs2sh.SteamInterval1d,
		})
		return err
	}))
	must(step("market.csfloat.latest", allowPlanGated, true, func() error {
		resp, err := client.Market.CSFloat.Latest(ctx, cs2sh.MarketLatestParams{Currency: cs2sh.CurrencyEUR})
		if err != nil {
			return err
		}
		if len(resp.Items) == 0 || resp.Currency != string(cs2sh.CurrencyEUR) {
			return fmt.Errorf("csfloat latest returned %d items in %q", len(resp.Items), resp.Currency)
		}
		return nil
	}))
	must(step("market.csfloat.history", allowPlanGated, true, func() error {
		_, err := client.Market.CSFloat.History(ctx, cs2sh.CSFloatHistoryParams{
			Items:    []string{selectedDoppler},
			Start:    daysAgo(3),
			Interval: cs2sh.CSFloatInterval1d,
		})
		return err
	}))
	must(step("archive.buff", allowPlanGated, true, func() error {
		_, err := client.Archive.Buff(ctx, cs2sh.ArchiveBuffParams{
			Items: []string{selectedItem},
			Start: start,
		})
		return err
	}))
	must(step("archive.youpin", allowPlanGated, true, func() error {
		_, err := client.Archive.Youpin(ctx, cs2sh.ArchiveYoupinParams{
			Items: []string{selectedItem},
			Start: daysAgo(3),
		})
		return err
	}))

	// Routes production may not serve yet. Read-only.
	mustOK(unreleasedStep("account", allowPlanGated, false, func() error {
		resp, err := client.Account(ctx)
		if err != nil {
			return err
		}
		if resp.Plan == "" || len(resp.Endpoints) == 0 {
			return fmt.Errorf("account response missing plan or endpoints")
		}
		return nil
	}))
	sales := cs2sh.SalesParams{MarketHashName: selectedItem, Start: daysAgo(1)}
	mustOK(unreleasedStep("sales.csfloat", allowPlanGated, true, func() error {
		_, err := client.Sales.CSFloat(ctx, sales)
		return err
	}))
	mustOK(unreleasedStep("sales.youpin", allowPlanGated, true, func() error {
		_, err := client.Sales.Youpin(ctx, sales)
		return err
	}))
	var caps *cs2sh.LiveCapabilitiesResponse
	if !mustOK(unreleasedStep("live.capabilities", allowPlanGated, false, func() error {
		var err error
		caps, err = client.Live.Capabilities(ctx, cs2sh.LiveCapabilitiesParams{})
		if err != nil {
			return err
		}
		if len(caps.Markets) == 0 {
			return fmt.Errorf("live capabilities lists no markets")
		}
		return nil
	})) {
		return
	}
	// At most one structured live call per market, only for markets the
	// capabilities manifest lists.
	listed := map[string]bool{}
	for _, m := range caps.Markets {
		listed[m.Market] = true
	}
	if listed["csfloat"] {
		mustOK(unreleasedStep("live.csfloat.listings", allowPlanGated, true, func() error {
			_, err := client.Live.CSFloat.Listings(ctx, cs2sh.LiveCSFloatListingsParams{MarketHashName: cs2sh.One(selectedItem)})
			return err
		}))
	}
	if listed["steam"] {
		mustOK(unreleasedStep("live.steam.listings", allowPlanGated, true, func() error {
			_, err := client.Live.Steam.Listings(ctx, cs2sh.LiveSteamListingsParams{MarketHashName: selectedItem})
			return err
		}))
	}
	if listed["youpin"] {
		mustOK(unreleasedStep("live.youpin.listings", allowPlanGated, true, func() error {
			_, err := client.Live.Youpin.Listings(ctx, cs2sh.LiveYoupinListingsParams{MarketHashName: selectedItem})
			return err
		}))
	}
}

func step(name string, allowPlanGated bool, gated bool, fn func() error) error {
	_, err := probe(name, allowPlanGated, gated, false, fn)
	return err
}

// unreleasedStep probes a route production may not serve yet (account, sales,
// live). A 404 there prints "not deployed <name>" and is not a failure.
// ok reports whether the call succeeded.
func unreleasedStep(name string, allowPlanGated bool, gated bool, fn func() error) (bool, error) {
	return probe(name, allowPlanGated, gated, true, fn)
}

func probe(name string, allowPlanGated, gated, unreleased bool, fn func() error) (bool, error) {
	started := time.Now()
	err := fn()
	if err != nil {
		if unreleased && cs2sh.IsNotFound(err) {
			fmt.Println("not deployed", name)
			return false, nil
		}
		if gated && allowPlanGated && cs2sh.IsForbidden(err) {
			fmt.Println("plan gated", name)
			return false, nil
		}
		return false, fmt.Errorf("%s: %w", name, err)
	}
	fmt.Printf("ok %s %dms\n", name, time.Since(started).Milliseconds())
	return true, nil
}

func mustOK(ok bool, err error) bool {
	must(err)
	return ok
}

func must(err error) {
	if err == nil {
		return
	}
	fmt.Fprintln(os.Stderr, err)
	os.Exit(1)
}

func daysAgo(days int) string {
	return time.Now().AddDate(0, 0, -days).Format("2006-01-02")
}

func pickRegularNames(schema *cs2sh.SchemaResponse, count int) []string {
	names := make([]string, 0, count)
	for name, item := range schema.Items {
		if item.Variant != nil || strings.Contains(name, " | Phase ") || strings.Contains(name, " | Ruby") {
			continue
		}
		if !item.IsTradable {
			continue
		}
		names = append(names, name)
		if len(names) >= count {
			break
		}
	}
	return names
}
