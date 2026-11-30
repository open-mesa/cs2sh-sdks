package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"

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

	resp, err := client.Liquidity.Items(context.Background())
	if err != nil {
		if cs2sh.IsForbidden(err) {
			fmt.Println("liquidity requires the Scale plan; upgrade at https://cs2.sh")
			return
		}
		fmt.Println("error:", err)
		return
	}

	watchlist := []string{
		"AK-47 | Redline (Field-Tested)",
		"AWP | Asiimov (Field-Tested)",
		"Desert Eagle | Blaze (Factory New)",
		"USP-S | Kill Confirmed (Minimal Wear)",
	}

	fmt.Printf("liquidity run_date: %s\n", resp.RunDate)
	const hdr = "%-38s %-20s %-16s\n"
	fmt.Printf(hdr, "item", "liquidity", "est. sale time")

	// Keep only the watchlist, then flatten that smaller response to rows.
	watched := cs2sh.ItemLiquidityResponse{RunDate: resp.RunDate, Items: map[string]cs2sh.ItemLiquidityItem{}}
	for _, name := range watchlist {
		it, ok := resp.Items[name]
		if !ok {
			fmt.Printf(hdr, trunc(name, 38), "(not found)", "")
			continue
		}
		fmt.Printf(hdr, trunc(name, 38), orNA(it.Liquidity), orNA(it.EstimatedSaleTime))
		watched.Items[name] = it
	}
	table, err := cs2sh.Rows(&watched)
	if err != nil {
		fmt.Println("rows:", err)
		return
	}

	out, err := exampleutil.OutputPath("liquidity.csv")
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

// orNA prints an optional enum value, or n/a when the server sent none.
func orNA[T ~string](p *T) string {
	if p == nil {
		return "n/a"
	}
	return string(*p)
}

func trunc(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n])
}
