package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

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

	resp, err := client.Schema(context.Background())
	if err != nil {
		fmt.Println("error:", err)
		return
	}

	fmt.Printf("schema %s generated at %s: %d items, %d collections\n",
		resp.SchemaVersion, resp.GeneratedAt, resp.Counts.Items, resp.Counts.Collections)

	type categoryCount struct {
		name  string
		count int64
	}
	cats := make([]categoryCount, 0, len(resp.Counts.ByCategory))
	for name, n := range resp.Counts.ByCategory {
		cats = append(cats, categoryCount{name, n})
	}
	sort.Slice(cats, func(i, j int) bool {
		if cats[i].count != cats[j].count {
			return cats[i].count > cats[j].count
		}
		return cats[i].name < cats[j].name
	})
	fmt.Printf("%-16s %8s\n", "category", "items")
	for _, c := range cats {
		fmt.Printf("%-16s %8d\n", c.name, c.count)
	}

	// Keep the tradable knives that have a BUFF or Youpin id, then flatten
	// that smaller schema with cs2sh.Rows: one row per item, its ids, rarity,
	// float range, wear, and variant fields as columns.
	knives := cs2sh.SchemaResponse{Items: map[string]cs2sh.SchemaItem{}}
	for name, item := range resp.Items {
		if item.Category != "skin" || !item.IsTradable || !strings.HasPrefix(name, "★") {
			continue
		}
		if item.IDs == nil || (item.IDs.Buff == nil && item.IDs.Youpin == nil) {
			continue
		}
		knives.Items[name] = item
	}
	table, err := cs2sh.Rows(&knives)
	if err != nil {
		fmt.Println("rows:", err)
		return
	}

	out, err := exampleutil.OutputPath("schema_knives.csv")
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
