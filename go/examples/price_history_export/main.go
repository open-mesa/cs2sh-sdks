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

func main() {
	key := os.Getenv("CS2SH_API_KEY")
	if key == "" {
		fmt.Println("set CS2SH_API_KEY to run this example")
		return
	}

	client := cs2sh.New(cs2sh.WithAPIKey(key))
	ctx := context.Background()

	items := []string{
		"AK-47 | Redline (Field-Tested)",
		"AWP | Asiimov (Field-Tested)",
	}
	start := time.Now().AddDate(0, 0, -30).Format("2006-01-02") // ~30 days ago, runtime clock
	end := time.Now().Format("2006-01-02")

	hist, err := client.Prices.History(ctx, cs2sh.PricesHistoryParams{
		Items:    items,
		Start:    start,
		End:      end,
		Interval: cs2sh.PricesInterval1d,
	})
	if err != nil {
		if cs2sh.IsForbidden(err) {
			fmt.Println("price history requires the Scale plan; upgrade at https://cs2.sh")
			return
		}
		fmt.Println("error:", err)
		return
	}

	// One row per item, variant, and bucket; each source's OHLC fields become
	// columns such as buff_close_ask and steam_ask_volume.
	table, err := cs2sh.Rows(hist)
	if err != nil {
		fmt.Println("rows:", err)
		return
	}
	fmt.Printf("price history %s to %s (interval %s): %d rows\n", hist.Start, hist.End, hist.Interval, len(table.Rows))
	printSample(table, "buff_close_ask")
	if !writeCSVFile("price_history.csv", table) {
		return
	}

	buff, err := client.Market.Buff.History(ctx, cs2sh.BuffHistoryParams{
		Items:    items,
		Start:    start,
		End:      end,
		Interval: cs2sh.BuffInterval1d,
	})
	if err != nil {
		if cs2sh.IsForbidden(err) {
			fmt.Println("buff history requires the Scale plan; upgrade at https://cs2.sh")
			return
		}
		fmt.Println("error:", err)
		return
	}
	// One row per item, variant, bucket (base, float or fade range), and
	// day, with the bucket's identity and its ask and bid OHLC.
	buffTable, err := cs2sh.Rows(buff)
	if err != nil {
		fmt.Println("rows:", err)
		return
	}
	fmt.Printf("buff history: %d rows across %d items\n", len(buffTable.Rows), len(buff.Items))
	writeCSVFile("buff_history.csv", buffTable)
}

func writeCSVFile(name string, table *cs2sh.Table) bool {
	out, err := exampleutil.OutputPath(name)
	if err == nil {
		var f *os.File
		if f, err = os.Create(out); err == nil {
			err = table.WriteCSV(f)
			if cerr := f.Close(); err == nil {
				err = cerr
			}
		}
	}
	if err != nil {
		fmt.Println("write csv:", err)
		return false
	}
	abs, _ := filepath.Abs(out)
	fmt.Println("wrote", abs)
	return true
}

// printSample prints the first and last few rows' item, bucket, and one price
// column.
func printSample(table *cs2sh.Table, column string) {
	rows := table.Rows
	if len(rows) == 0 {
		return
	}
	index := map[string]int{}
	for i, name := range table.Columns {
		index[name] = i
	}
	const hdr = "%-34s %-8s %-22s %14s\n"
	fmt.Printf(hdr, "item", "variant", "bucket", column)
	show := func(r []any) {
		name := r[index["market_hash_name"]]
		variant := r[index["variant"]]
		bucket := r[index["bucket"]]
		fmt.Printf(hdr, trunc(fmt.Sprint(name), 34), variant, bucket, cell(r[index[column]]))
	}
	n := 3
	for i := 0; i < n && i < len(rows); i++ {
		show(rows[i])
	}
	if len(rows) > 2*n {
		fmt.Println("  ...")
	}
	for i := max(n, len(rows)-n); i < len(rows); i++ {
		show(rows[i])
	}
}

func cell(v any) string {
	if f, ok := v.(float64); ok {
		return fmt.Sprintf("%.2f", f)
	}
	return "n/a"
}

func trunc(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n])
}
