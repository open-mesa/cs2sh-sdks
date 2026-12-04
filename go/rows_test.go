package cs2sh

import (
	"encoding/json"
	"errors"
	"os"
	"reflect"
	"sort"
	"testing"
)

// The conformance rows-* cases pin the columns and CSV lines of real
// fixtures against codegen/rows_ref.py. These tests cover what they do not:
// the Go entry point, the generated table, and the walk's edge cases.

func decodeFixture[T any](t *testing.T, name string) *T {
	t.Helper()
	v := new(T)
	if err := json.Unmarshal(loadFixture(t, name), v); err != nil {
		t.Fatalf("decode %s: %v", name, err)
	}
	return v
}

func mustRows(t *testing.T, resp any) *Table {
	t.Helper()
	table, err := Rows(resp)
	if err != nil {
		t.Fatal(err)
	}
	return table
}

// column returns the values of the named column, in row order.
func column(t *testing.T, table *Table, name string) []any {
	t.Helper()
	for i, c := range table.Columns {
		if c == name {
			out := make([]any, len(table.Rows))
			for j, row := range table.Rows {
				out[j] = row[i]
			}
			return out
		}
	}
	t.Fatalf("no column %q in %v", name, table.Columns)
	return nil
}

func wantColumn(t *testing.T, table *Table, name string, want ...any) {
	t.Helper()
	if got := column(t, table, name); !reflect.DeepEqual(got, want) {
		t.Fatalf("%s = %#v, want %#v", name, got, want)
	}
}

func TestRowTablesMatchIR(t *testing.T) {
	raw, err := os.ReadFile("../spec/ir.json")
	if err != nil {
		t.Fatal(err)
	}
	var ir struct {
		Rows map[string]struct {
			Columns []struct {
				Name string `json:"name"`
			} `json:"columns"`
		} `json:"rows"`
	}
	if err := json.Unmarshal(raw, &ir); err != nil {
		t.Fatal(err)
	}
	if len(rowTables) != len(ir.Rows) {
		t.Fatalf("rowTables has %d types, the IR rows table %d", len(rowTables), len(ir.Rows))
	}
	for typ, spec := range rowTables {
		want, ok := ir.Rows[typ.Name()]
		if !ok {
			t.Errorf("%s is not in the IR rows table", typ.Name())
			continue
		}
		// The zero value of every type flattens without a panic to no rows,
		// with every column of the table.
		table := mustRows(t, reflect.New(typ).Interface())
		if len(table.Rows) != 0 || len(table.Columns) != len(want.Columns) || len(spec.columns) != len(want.Columns) {
			t.Errorf("%s: %d rows, %d columns, want 0 and %d", typ.Name(), len(table.Rows), len(table.Columns), len(want.Columns))
			continue
		}
		for i, c := range want.Columns {
			if table.Columns[i] != c.Name {
				t.Errorf("%s column %d = %q, want %q", typ.Name(), i, table.Columns[i], c.Name)
			}
		}
	}
}

func TestRowsUnsupportedIsUsageError(t *testing.T) {
	var nilPrices *LatestPricesResponse
	for name, resp := range map[string]any{
		"fx":         &FXResponse{},
		"health":     &HealthResponse{},
		"live":       &LiveCapabilitiesResponse{},
		"item":       &Item{},
		"nil":        nil,
		"nil ptr":    nilPrices,
		"not struct": []int{1},
	} {
		if _, err := Rows(resp); !errors.Is(err, ErrUsage) {
			t.Errorf("%s: err = %v, want ErrUsage", name, err)
		}
	}
}

func TestRowsValueAndPointer(t *testing.T) {
	resp := decodeFixture[ItemLiquidityResponse](t, "liquidity-items.json")
	byPtr := mustRows(t, resp)
	byValue := mustRows(t, *resp)
	if !reflect.DeepEqual(byPtr, byValue) || len(byPtr.Rows) == 0 {
		t.Fatalf("value and pointer disagree or give no rows: %d vs %d", len(byPtr.Rows), len(byValue.Rows))
	}
	// A named enum value comes out as a plain string.
	if _, ok := column(t, byPtr, "liquidity")[0].(string); !ok {
		t.Fatalf("liquidity cell is %T, want string", column(t, byPtr, "liquidity")[0])
	}
}

func TestRowsCellTypes(t *testing.T) {
	resp := decodeFixture[SchemaResponse](t, "schema.json")
	table := mustRows(t, resp)
	keys := make([]string, 0, len(resp.Items))
	for k := range resp.Items {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	first := resp.Items[keys[0]]
	row := table.Rows[0]
	cell := func(name string) any {
		for i, c := range table.Columns {
			if c == name {
				return row[i]
			}
		}
		t.Fatalf("no column %q", name)
		return nil
	}
	if cell("market_hash_name") != keys[0] || cell("category") != string(first.Category) {
		t.Fatalf("key or category cell wrong: %#v %#v", cell("market_hash_name"), cell("category"))
	}
	if _, ok := cell("is_tradable").(bool); !ok {
		t.Fatalf("is_tradable is %T, want bool", cell("is_tradable"))
	}
	if _, ok := cell("def_index").(int64); !ok {
		t.Fatalf("def_index is %T, want int64", cell("def_index"))
	}
	if _, ok := cell("float_range_min").(float64); !ok {
		t.Fatalf("float_range_min is %T, want float64", cell("float_range_min"))
	}
	// A large integer keeps every digit.
	for _, v := range column(t, table, "ids_c5game") {
		if v == int64(1057744043233132544) {
			return
		}
	}
	t.Fatal("the c5game id above 2^53 is not in the rows")
}

func TestRowsWalk(t *testing.T) {
	// Keys sort by code point: U+FF5E before U+1F600, which UTF-16 order
	// would reverse. Each item's base entry comes before its variants.
	body := `{"currency":"EUR","start":"s","end":"e","response_time":"r","items":{
		"～":{"market_hash_name":"～","intervals":{}},
		"😀":{"market_hash_name":"😀","intervals":{"12h":{"count":0,"data":[]}}},
		"A":{"market_hash_name":"A",
			"intervals":{"12h":{"count":1,"data":[{"bucket":"b3","time":"t3","price":3}]},
			             "1h":{"count":2,"data":[{"bucket":"b1","time":"t1","price":1.5},{"bucket":"b2","time":"t2","price":null}]}},
			"variants":{
				"b":{"market_hash_name":"A","name":"A | b","display_name":"b","version":"vb","intervals":{"4h":{"count":1,"data":[{"bucket":"b4","time":"t4","price":4}]}}},
				"B":{"market_hash_name":"A","name":"A | B","display_name":"B","version":"vB","intervals":{}}
			}}
	}}`
	var resp ArchiveYoupinResponse
	if err := json.Unmarshal([]byte(body), &resp); err != nil {
		t.Fatal(err)
	}
	table := mustRows(t, &resp)
	// A: 1h gives two rows and 12h one, in the table's key order (1h, 4h,
	// 12h), not the wire's. Variant B has no intervals (first level empty), so
	// no rows; variant b one. The U+FF5E item has none; the emoji item's empty
	// 12h data (a deeper level) gives one row padded with nulls.
	wantColumn(t, table, "market_hash_name", "A", "A", "A", "A", "～"[:0]+"\U0001F600")
	wantColumn(t, table, "variant", "", "", "", "b", "")
	wantColumn(t, table, "interval", "1h", "1h", "12h", "4h", "12h")
	wantColumn(t, table, "count", int64(2), int64(2), int64(1), int64(1), int64(0))
	wantColumn(t, table, "price", 1.5, nil, 3.0, 4.0, nil)
	wantColumn(t, table, "bucket", "b1", "b2", "b3", "b4", nil)
	wantColumn(t, table, "currency", "EUR", "EUR", "EUR", "EUR", "EUR")
	// The base item type has no name field, so its rows read null there.
	wantColumn(t, table, "name", nil, nil, nil, "A | b", nil)
}

func TestRowsCodePointOrder(t *testing.T) {
	body := `{"currency":"USD","response_time":"r","items":{
		"😀":{"market_hash_name":"x"},"～":{"market_hash_name":"y"},
		"b":{"market_hash_name":"b"},"B":{"market_hash_name":"B"},"é":{"market_hash_name":"e"}}}`
	var resp LatestPricesResponse
	if err := json.Unmarshal([]byte(body), &resp); err != nil {
		t.Fatal(err)
	}
	wantColumn(t, mustRows(t, &resp), "market_hash_name", "B", "b", "é", "～", "\U0001F600")
}

func TestRowsSalesPage(t *testing.T) {
	resp := decodeFixture[CSFloatSalesResponse](t, "sales-csfloat.json")
	table := mustRows(t, resp)
	if len(table.Rows) != len(resp.Sales) || len(table.Rows) == 0 {
		t.Fatalf("rows = %d, want one per sale (%d)", len(table.Rows), len(resp.Sales))
	}
	for _, v := range column(t, table, "market_hash_name") {
		if v != resp.MarketHashName {
			t.Fatalf("market_hash_name cell %#v, want the page's %q", v, resp.MarketHashName)
		}
	}
	empty := &CSFloatSalesResponse{Currency: "USD"}
	table = mustRows(t, empty)
	if len(table.Rows) != 0 || len(table.Columns) == 0 {
		t.Fatalf("an empty page gives %d rows and %d columns", len(table.Rows), len(table.Columns))
	}
}
