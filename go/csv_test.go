package cs2sh

import (
	"errors"
	"math"
	"strings"
	"testing"
)

type testLabel string

func writeCSV(t *testing.T, table *Table) string {
	t.Helper()
	var buf strings.Builder
	if err := table.WriteCSV(&buf); err != nil {
		t.Fatal(err)
	}
	return buf.String()
}

func TestWriteCSVCells(t *testing.T) {
	ask := 128.31
	var none *float64
	table := &Table{
		Columns: []string{"s", "f", "i", "b", "n"},
		Rows: [][]any{
			{"a", 142.0, int64(90), true, nil},
			{"", 1e-7, int64(math.MaxInt64), false, none},
			{testLabel("named"), math.Copysign(0, -1), 7, &ask, uint64(math.MaxUint64)},
			{"x", 1e21, int32(-3), float32(0.1), -2.5},
		},
	}
	want := "s,f,i,b,n\r\n" +
		"a,142,90,true,\r\n" +
		",0.0000001,9223372036854775807,false,\r\n" +
		"named,0,7,128.31,18446744073709551615\r\n" +
		"x,1000000000000000000000,-3,0.1,-2.5\r\n"
	if got := writeCSV(t, table); got != want {
		t.Fatalf("output =\n%q\nwant\n%q", got, want)
	}
}

func TestWriteCSVQuoting(t *testing.T) {
	table := &Table{
		Columns: []string{"name", "a,b"},
		Rows: [][]any{
			{`AWP | Asiimov (Field-Tested)`, `has "quotes", a comma` + "\nand a newline"},
			{"cr\r", `"`},
		},
	}
	want := "name,\"a,b\"\r\n" +
		"AWP | Asiimov (Field-Tested),\"has \"\"quotes\"\", a comma\nand a newline\"\r\n" +
		"\"cr\r\",\"\"\"\"\r\n"
	if got := writeCSV(t, table); got != want {
		t.Fatalf("output = %q, want %q", got, want)
	}
}

func TestWriteCSVNoRowsWritesHeader(t *testing.T) {
	if got := writeCSV(t, &Table{Columns: []string{"market_hash_name", "currency"}}); got != "market_hash_name,currency\r\n" {
		t.Fatalf("output = %q", got)
	}
}

func TestWriteCSVInvalidTableWritesNothing(t *testing.T) {
	for name, row := range map[string][]any{
		"short row":   {"a"},
		"long row":    {"a", "b", "c"},
		"slice cell":  {"a", []string{"b"}},
		"struct cell": {"a", Item{}},
		"nan":         {"a", math.NaN()},
		"inf":         {"a", math.Inf(1)},
	} {
		table := &Table{Columns: []string{"x", "y"}, Rows: [][]any{{"ok", "ok"}, row}}
		var buf strings.Builder
		err := table.WriteCSV(&buf)
		if !errors.Is(err, ErrUsage) {
			t.Errorf("%s: err = %v, want ErrUsage", name, err)
		}
		if buf.Len() != 0 {
			t.Errorf("%s: wrote %q before failing", name, buf.String())
		}
	}
}

func TestWriteCSVFromRows(t *testing.T) {
	table := mustRows(t, decodeFixture[LatestPricesResponse](t, "latest-prices.json"))
	lines := strings.Split(strings.TrimSuffix(writeCSV(t, table), "\r\n"), "\r\n")
	if len(lines) != len(table.Rows)+1 {
		t.Fatalf("lines = %d, want header + %d", len(lines), len(table.Rows))
	}
	if lines[0] != strings.Join(table.Columns, ",") {
		t.Fatalf("header = %q", lines[0])
	}
}
