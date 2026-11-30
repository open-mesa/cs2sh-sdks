package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"sort"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
	"github.com/open-mesa/cs2sh-sdks/go/internal/exampleutil"
)

const base = "★ Karambit | Doppler (Factory New)"

// phaseRow is one CSV row built by hand, in the order of phaseColumns: the
// best ask and bid are computed here, so they are not fields cs2sh.Rows could
// flatten. A nil pointer is an empty cell.
func phaseRow(v cs2sh.Variant, ask, bid *float64) []any {
	return []any{string(v.Version), v.DisplayName, ask, bid}
}

var phaseColumns = []string{"version", "display_name", "best_ask", "best_bid"}

func main() {
	key := os.Getenv("CS2SH_API_KEY")
	if key == "" {
		fmt.Println("set CS2SH_API_KEY to run this example")
		return
	}

	client := cs2sh.New(cs2sh.WithAPIKey(key))

	resp, err := client.Prices.Latest(context.Background(), cs2sh.LatestPricesParams{Items: []string{base}})
	if err != nil {
		if cs2sh.IsForbidden(err) {
			fmt.Println("this key cannot read prices; check your plan at https://cs2.sh")
			return
		}
		fmt.Println("error:", err)
		return
	}
	for _, ie := range resp.Errors { // partial success: errors[] is not a failed request
		fmt.Printf("note: %s -> %s (%s)\n", ie.Item, ie.Code, ie.Message)
	}

	item, ok := resp.Items[base]
	if !ok {
		fmt.Printf("%s: no data in latest cache\n", base)
		return
	}

	fmt.Printf("%s (prices in %s)\n", item.MarketHashName, resp.Currency)
	fmt.Printf("variants: %d\n", len(item.Variants))
	if len(item.Variants) == 0 {
		fmt.Println("no variants present for this item (empty data); nothing to export")
		return
	}

	keys := make([]string, 0, len(item.Variants))
	for k := range item.Variants {
		keys = append(keys, k)
	}
	sort.Strings(keys)

	const hdr = "%-12s %-16s %10s %10s\n"
	fmt.Printf(hdr, "version", "display_name", "best_ask", "best_bid")
	compareSources := []cs2sh.Source{cs2sh.SourceCSFloat, cs2sh.SourceYoupin, cs2sh.SourceBuff}

	table := &cs2sh.Table{Columns: phaseColumns, Rows: make([][]any, 0, len(keys))}
	for _, k := range keys {
		v := item.Variants[k]
		ask := cs2sh.BestAsk(v, compareSources...)
		bid := cs2sh.BestBid(v, compareSources...)

		fmt.Printf(hdr, v.Version, trunc(v.DisplayName, 16), money(ask), money(bid))
		table.Rows = append(table.Rows, phaseRow(v, ask, bid))
	}

	// Look a variant up by its stable version code, not its display name.
	ruby := cs2sh.GetVariant(item, cs2sh.VersionCodeRuby)
	switch {
	case ruby == nil:
		fmt.Printf("\ndirect lookup %s: not present for this knife\n", cs2sh.VersionCodeRuby)
	default:
		if e := ruby.BestAskEntry(compareSources...); e != nil {
			fmt.Printf("\ndirect lookup %s (%s): present, best ask %.2f on %s, best bid %s\n",
				ruby.Version, ruby.DisplayName,
				e.Price, e.Source, money(cs2sh.BestBid(*ruby, compareSources...)))
		} else {
			fmt.Printf("\ndirect lookup %s (%s): present, no asks\n", ruby.Version, ruby.DisplayName)
		}
	}

	out, err := exampleutil.OutputPath("doppler_phases.csv")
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
	fmt.Println("wrote", abs)
}

func money(p *float64) string {
	if p == nil {
		return "n/a"
	}
	return fmt.Sprintf("%.2f", *p)
}

func trunc(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n])
}
