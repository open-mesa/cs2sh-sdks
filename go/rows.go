package cs2sh

import (
	"reflect"
	"sort"
	"strings"
	"sync"
)

// Table is a flattened response: the column names, then one row per record,
// each row holding one value per column in the same order. A value is a
// string, int64, float64, bool, or nil for an absent or null field.
//
// [Rows] builds a Table from a response; a Table built by hand works the same
// with [Table.WriteCSV].
type Table struct {
	Columns []string
	Rows    [][]any
}

// Rows flattens a response into a [Table], the same way in every cs2.sh SDK
// (conformance rules R29-R31). The columns and the walk come from the
// generated rows table, so every row has every column whatever the response
// holds, and fields the SDK does not model never become columns.
//
// Supported, as a pointer or a value: latest prices, price history, the
// archives, the BUFF, Steam, and CSFloat book latest and history responses,
// liquidity items, the schema, and the CSFloat and Youpin sales pages.
// Anything else is a usage error ([ErrUsage]).
//
// An item-map response gives, for each item in key order, the base entry
// (variant "") and then, where the table says so, each of its variants in key
// order. Keys sort by Unicode code point. Each entry gives one row per point of
// its series (data, buckets, orders, the sampling intervals, ...), or one row
// when the table walks no series. A sales page gives one row per sale.
//
// Go models hold a required number or boolean as a value, so a field the
// server left out of a 2xx body reads as its zero value rather than nil.
func Rows(resp any) (*Table, error) {
	v := reflect.ValueOf(resp)
	for v.Kind() == reflect.Pointer || v.Kind() == reflect.Interface {
		if v.IsNil() {
			return nil, newUsageError("rows: nil response")
		}
		v = v.Elem()
	}
	var spec *rowTable
	if v.IsValid() {
		spec = rowTables[v.Type()]
	}
	if spec == nil {
		return nil, newUsageError("rows: %T has no rows table", resp)
	}
	w := &rowWalker{
		spec: spec,
		root: v,
		objs: make([]reflect.Value, len(spec.levels)+1),
		keys: make([]any, len(spec.levels)+1),
	}
	columns := make([]string, len(spec.columns))
	for i, c := range spec.columns {
		columns[i] = c.name
	}
	if spec.root == rowRootResponse {
		w.entry(nil, nil, v)
		return &Table{Columns: columns, Rows: w.out}, nil
	}
	items := wireField(v, "items")
	for _, key := range sortedMapKeys(items) {
		entry := mapValue(items, key)
		w.entry(key, "", entry)
		if !spec.variants {
			continue
		}
		variants := wireField(entry, "variants")
		for _, vkey := range sortedMapKeys(variants) {
			w.entry(key, vkey, mapValue(variants, vkey))
		}
	}
	return &Table{Columns: columns, Rows: w.out}, nil
}

// The generated rows table (rows_gen.go) is built from these types.
type (
	rowTable struct {
		root     rowRoot
		variants bool
		levels   []rowLevel
		columns  []rowColumn
	}
	rowRoot   string
	rowSource string
	rowKind   string
	rowLevel  struct {
		kind      rowKind
		field     string   // the wire name of the collection below the parent
		keyColumn string   // fields levels: the column holding the field name
		keys      []string // fields levels: the field names, in order
	}
	rowColumn struct {
		name  string
		from  rowSource
		level int      // level and level_key columns: 0 is the entry
		path  []string // level and response columns: wire names
	}
)

const (
	rowRootItems    rowRoot = "items"    // the items map, then each item's variants
	rowRootResponse rowRoot = "response" // the response itself is the one entry

	rowLevelArray  rowKind = "array"  // one child per element, in order
	rowLevelFields rowKind = "fields" // one child per listed field that is present

	rowFromKey      rowSource = "key"       // the item key
	rowFromVariant  rowSource = "variant"   // the variant key, "" for the base entry
	rowFromResponse rowSource = "response"  // the value at path in the response
	rowFromLevel    rowSource = "level"     // the value at path in that level's object
	rowFromLevelKey rowSource = "level_key" // that level's field name
)

// rowWalker walks one response. objs[0] is the current entry and objs[i] the
// current child of level i; an invalid Value is null. keys[i] is level i's
// field name for a fields level, else nil.
type rowWalker struct {
	spec         *rowTable
	root         reflect.Value
	key, variant any
	objs         []reflect.Value
	keys         []any
	out          [][]any
}

func (w *rowWalker) entry(key, variant any, entry reflect.Value) {
	w.key, w.variant = key, variant
	w.objs[0] = entry
	w.expand(0)
}

// expand emits the rows below objs[depth]. An empty or missing collection at
// the first level gives the entry no rows; at a deeper level it gives one row
// whose columns from that level down are null (R30).
func (w *rowWalker) expand(depth int) {
	if depth == len(w.spec.levels) {
		w.emit()
		return
	}
	level := w.spec.levels[depth]
	holder := wireField(w.objs[depth], level.field)
	n := 0
	switch level.kind {
	case rowLevelArray:
		if holder.Kind() == reflect.Slice {
			n = holder.Len()
			for i := 0; i < n; i++ {
				w.descend(depth, deref(holder.Index(i)), nil)
			}
		}
	case rowLevelFields:
		for _, name := range level.keys {
			if child := wireField(holder, name); child.IsValid() {
				n++
				w.descend(depth, child, name)
			}
		}
	}
	if n == 0 && depth > 0 {
		for i := depth + 1; i < len(w.objs); i++ {
			w.objs[i], w.keys[i] = reflect.Value{}, nil
		}
		w.emit()
	}
}

func (w *rowWalker) descend(depth int, child reflect.Value, key any) {
	w.objs[depth+1], w.keys[depth+1] = child, key
	w.expand(depth + 1)
}

func (w *rowWalker) emit() {
	row := make([]any, len(w.spec.columns))
	for i, c := range w.spec.columns {
		switch c.from {
		case rowFromKey:
			row[i] = w.key
		case rowFromVariant:
			row[i] = w.variant
		case rowFromResponse:
			row[i] = scalarAt(w.root, c.path)
		case rowFromLevel:
			row[i] = scalarAt(w.objs[c.level], c.path)
		case rowFromLevelKey:
			row[i] = w.keys[c.level]
		}
	}
	w.out = append(w.out, row)
}

// scalarAt is the scalar at path (wire names) below v, or nil when a step is
// missing or null or the value is not a scalar.
func scalarAt(v reflect.Value, path []string) any {
	for _, name := range path {
		v = wireField(v, name)
	}
	switch v.Kind() {
	case reflect.String:
		return v.String() // a named enum type becomes a plain string
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64:
		return v.Int()
	case reflect.Float32, reflect.Float64:
		return v.Float()
	case reflect.Bool:
		return v.Bool()
	}
	return nil
}

// wireField is the field of struct v, or the entry of map v, with the given
// wire name, pointers dereferenced. It is invalid when v is invalid or the
// field is missing or null.
func wireField(v reflect.Value, name string) reflect.Value {
	v = deref(v)
	switch v.Kind() {
	case reflect.Struct:
		if i, ok := wireIndex(v.Type())[name]; ok {
			return deref(v.Field(i))
		}
	case reflect.Map:
		if v.Type().Key().Kind() == reflect.String {
			return mapValue(v, name)
		}
	}
	return reflect.Value{}
}

func mapValue(m reflect.Value, key string) reflect.Value {
	return deref(m.MapIndex(reflect.ValueOf(key).Convert(m.Type().Key())))
}

// deref follows pointers and interfaces; nil gives an invalid Value.
func deref(v reflect.Value) reflect.Value {
	for v.Kind() == reflect.Pointer || v.Kind() == reflect.Interface {
		if v.IsNil() {
			return reflect.Value{}
		}
		v = v.Elem()
	}
	return v
}

// sortedMapKeys are the keys of a string-keyed map in Unicode code point order
// (Go compares strings by UTF-8 bytes, which is the same order); none for
// anything else.
func sortedMapKeys(m reflect.Value) []string {
	if m.Kind() != reflect.Map || m.Type().Key().Kind() != reflect.String {
		return nil
	}
	keys := make([]string, 0, m.Len())
	for _, k := range m.MapKeys() {
		keys = append(keys, k.String())
	}
	sort.Strings(keys)
	return keys
}

var wireIndexes sync.Map // reflect.Type -> map[string]int

// wireIndex maps the wire names of a struct type's fields to their indexes.
// Unexported, embedded, and json:"-" fields (respMeta, Extra) have none.
func wireIndex(t reflect.Type) map[string]int {
	if m, ok := wireIndexes.Load(t); ok {
		return m.(map[string]int)
	}
	m := make(map[string]int, t.NumField())
	for i := 0; i < t.NumField(); i++ {
		f := t.Field(i)
		if !f.IsExported() || f.Anonymous {
			continue
		}
		name, _, _ := strings.Cut(f.Tag.Get("json"), ",")
		if name != "" && name != "-" {
			m[name] = i
		}
	}
	wireIndexes.Store(t, m)
	return m
}
