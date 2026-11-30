package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"time"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
	"github.com/open-mesa/cs2sh-sdks/go/internal/exampleutil"
)

const item = "AK-47 | Redline (Field-Tested)"

// saleRow is one line of the combined CSV, in the order of saleColumns. A
// cs2sh.Table is plain columns and rows, so a table that mixes several
// responses can be built by hand and still be written by Table.WriteCSV (a
// nil pointer is an empty cell).
func saleRow(date, source string, price, volume, supply *float64) []any {
	return []any{date, source, price, volume, supply}
}

var saleColumns = []string{"date", "source", "price", "volume", "supply"}

func main() {
	key := os.Getenv("CS2SH_API_KEY")
	if key == "" {
		fmt.Println("set CS2SH_API_KEY to run this example")
		return
	}

	client := cs2sh.New(cs2sh.WithAPIKey(key))
	ctx := context.Background()
	start := time.Now().AddDate(-1, 0, 0).Format("2006-01-02") // ~1 year ago, runtime clock

	combined := &cs2sh.Table{Columns: saleColumns}

	cf, err := client.Archive.CSFloat(ctx, cs2sh.ArchiveCSFloatParams{Items: []string{item}, Start: start})
	if err != nil {
		if cs2sh.IsForbidden(err) {
			fmt.Println("archive endpoints require the Scale plan; upgrade at https://cs2.sh")
			return
		}
		fmt.Println("csfloat error:", err)
		return
	}
	if it, ok := cf.Items[item]; ok && len(it.Data) > 0 {
		first, last := it.Data[0], it.Data[len(it.Data)-1]
		fmt.Printf("csfloat:   %d days, %s -> %s, latest price %s volume %d\n",
			it.Count, first.Date, last.Date, money(last.Price), last.Volume)
		for _, b := range it.Data {
			vol := float64(b.Volume)
			combined.Rows = append(combined.Rows, saleRow(b.Date, "csfloat", b.Price, &vol, nil))
		}
	} else {
		fmt.Println("csfloat:   no data")
	}

	st, err := client.Archive.Steam(ctx, cs2sh.ArchiveSteamParams{
		Items:    []string{item},
		Start:    start,
		Interval: cs2sh.SteamInterval1d,
	})
	if err != nil {
		fmt.Println("steam error:", err)
		return
	}
	if it, ok := st.Items[item]; ok && len(it.Data) > 0 {
		first, last := it.Data[0], it.Data[len(it.Data)-1]
		fmt.Printf("steam:     %d buckets, %s -> %s, latest price %s volume %s\n",
			it.Count, first.Bucket, last.Bucket, money(last.Price), intPtr(last.Volume))
		for _, b := range it.Data {
			combined.Rows = append(combined.Rows, saleRow(b.Bucket, "steam", b.Price, intToFloatPtr(b.Volume), nil))
		}
	} else {
		fmt.Println("steam:     no data")
	}

	ag, err := client.Archive.History(ctx, cs2sh.ArchiveHistoryParams{
		Items:    []string{item},
		Start:    start,
		Sources:  []cs2sh.ArchiveSource{cs2sh.ArchiveSourceAggregate},
		Interval: cs2sh.ArchiveInterval1d,
	})
	if err != nil {
		fmt.Println("history error:", err)
		return
	}
	if it, ok := ag.Items[item]; ok && len(it.Data) > 0 {
		first, last := it.Data[0], it.Data[len(it.Data)-1]
		var lp ardata
		if last.Aggregate != nil {
			lp = ardata{last.Aggregate.Ask, last.Aggregate.HourlyVolume, last.Aggregate.TotalSupply}
		}
		fmt.Printf("aggregate: %d buckets, %s -> %s, latest price %s volume %s supply %s\n",
			it.Count, first.Bucket, last.Bucket, money(lp.price), money(lp.volume), money(lp.supply))
		for _, b := range it.Data {
			a := b.Aggregate
			if a == nil {
				continue
			}
			combined.Rows = append(combined.Rows, saleRow(b.Bucket, "aggregate", a.Ask, a.HourlyVolume, a.TotalSupply))
		}
	} else {
		fmt.Println("aggregate: no data")
	}

	out, err := exampleutil.OutputPath("archive_sales.csv")
	if err != nil {
		fmt.Println("output path:", err)
		return
	}
	f, err := os.Create(out)
	if err != nil {
		fmt.Println("write csv:", err)
		return
	}
	if err := combined.WriteCSV(f); err != nil {
		f.Close()
		fmt.Println("write csv:", err)
		return
	}
	if err := f.Close(); err != nil {
		fmt.Println("write csv:", err)
		return
	}
	abs, _ := filepath.Abs(out)
	fmt.Printf("wrote %s (%d rows)\n", abs, len(combined.Rows))
}

type ardata struct {
	price, volume, supply *float64
}

func money(p *float64) string {
	if p == nil {
		return "n/a"
	}
	return fmt.Sprintf("%.2f", *p)
}

func intPtr(p *int64) string {
	if p == nil {
		return "n/a"
	}
	return strconv.FormatInt(*p, 10)
}

func intToFloatPtr(p *int64) *float64 {
	if p == nil {
		return nil
	}
	v := float64(*p)
	return &v
}
