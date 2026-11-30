// Command sales_pages pages through recent CSFloat sales for one item and
// writes them as CSV.
//
// Sales.CSFloatPages yields one response per page and follows
// page.next_cursor for you; Sales.CSFloatIter yields the sales themselves.
// Each page flattens with cs2sh.Rows to the same columns, so the pages' rows
// concatenate into one table.
package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"time"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
	"github.com/open-mesa/cs2sh-sdks/go/internal/exampleutil"
)

const (
	item     = "AK-47 | Redline (Field-Tested)"
	maxPages = 3
)

func main() {
	if os.Getenv("CS2SH_API_KEY") == "" {
		fmt.Println("set CS2SH_API_KEY to run this example")
		return
	}
	client := cs2sh.New()
	start := time.Now().AddDate(0, 0, -30).Format("2006-01-02")

	var table *cs2sh.Table
	number := 0
	for page, err := range client.Sales.CSFloatPages(context.Background(), cs2sh.SalesParams{MarketHashName: item, Start: start}) {
		if err != nil {
			switch {
			case cs2sh.IsNotFound(err):
				fmt.Println("POST /v1/sales/csfloat is not deployed on this server yet")
			case cs2sh.IsForbidden(err):
				fmt.Println("sales.csfloat was rejected for this key:", err)
			default:
				fmt.Println("error:", err)
			}
			return
		}
		pageTable, err := cs2sh.Rows(page)
		if err != nil {
			fmt.Println("rows:", err)
			return
		}
		if table == nil {
			table = pageTable
		} else {
			table.Rows = append(table.Rows, pageTable.Rows...)
		}
		number++
		fmt.Printf("page %d: %d sales in %s\n", number, len(pageTable.Rows), page.Currency)
		if number >= maxPages {
			break // stopping early sends no further request
		}
	}

	if table == nil || len(table.Rows) == 0 {
		fmt.Printf("no CSFloat sales for %q since %s\n", item, start)
		return
	}
	newest := table.Rows[0]
	price := newest[slices.Index(table.Columns, "price")]
	when := newest[slices.Index(table.Columns, "time")]
	fmt.Printf("newest sale: %v at %v\n", price, when)

	out, err := exampleutil.OutputPath("sales_csfloat.csv")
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
		return
	}
	abs, _ := filepath.Abs(out)
	fmt.Printf("wrote %s (%d rows)\n", abs, len(table.Rows))
}
