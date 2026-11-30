package cs2sh

import (
	"bufio"
	"io"
	"math"
	"reflect"
	"strconv"
	"strings"
)

// WriteCSV writes t as CSV, the same way in every cs2.sh SDK (rule R31): a
// header line of the column names, then one line per row, every line ending
// CRLF. A table with no rows writes the header alone.
//
// Cells: nil is empty; strings as they are; booleans true or false; integers
// in decimal with every digit; other numbers in their shortest round-trip
// decimal form, in plain notation with no exponent and no trailing ".0"
// (142.0 is 142, 1e-7 is 0.0000001, -0 is 0). A cell holding a comma, a double
// quote, CR, or LF is quoted, its quotes doubled. Pointers are followed, a nil
// pointer being an empty cell, and named string, integer, float, and boolean
// types are written as their underlying value.
//
// A row whose length differs from the columns, or a cell of any other type
// (or a NaN or infinite number), is a usage error ([ErrUsage]) and nothing is
// written.
func (t *Table) WriteCSV(w io.Writer) error {
	for i, row := range t.Rows {
		if len(row) != len(t.Columns) {
			return newUsageError("csv: row %d has %d cells for %d columns", i, len(row), len(t.Columns))
		}
		for j, v := range row {
			if _, ok := csvCell(v); !ok {
				return newUsageError("csv: row %d column %q holds %T, not a finite scalar", i, t.Columns[j], v)
			}
		}
	}
	bw := bufio.NewWriter(w)
	writeRecord(bw, t.Columns)
	record := make([]string, len(t.Columns))
	for _, row := range t.Rows {
		for i, v := range row {
			record[i], _ = csvCell(v)
		}
		writeRecord(bw, record)
	}
	return bw.Flush()
}

// writeRecord writes one CRLF-terminated line. bufio.Writer keeps the first
// write error and returns it from Flush.
func writeRecord(w *bufio.Writer, record []string) {
	for i, field := range record {
		if i > 0 {
			_ = w.WriteByte(',')
		}
		if strings.ContainsAny(field, ",\"\r\n") {
			_, _ = w.WriteString(`"` + strings.ReplaceAll(field, `"`, `""`) + `"`)
		} else {
			_, _ = w.WriteString(field)
		}
	}
	_, _ = w.WriteString("\r\n")
}

// csvCell is a value's R31 cell text, and false for a value it cannot write.
func csvCell(v any) (string, bool) {
	switch x := v.(type) {
	case nil:
		return "", true
	case string:
		return x, true
	case bool:
		return strconv.FormatBool(x), true
	case int64:
		return strconv.FormatInt(x, 10), true
	case float64:
		return formatFloat(x, 64)
	}
	rv := reflect.ValueOf(v)
	switch rv.Kind() {
	case reflect.Pointer:
		if rv.IsNil() {
			return "", true
		}
		return csvCell(rv.Elem().Interface())
	case reflect.String:
		return rv.String(), true
	case reflect.Bool:
		return strconv.FormatBool(rv.Bool()), true
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64:
		return strconv.FormatInt(rv.Int(), 10), true
	case reflect.Uint, reflect.Uint8, reflect.Uint16, reflect.Uint32, reflect.Uint64, reflect.Uintptr:
		return strconv.FormatUint(rv.Uint(), 10), true
	case reflect.Float32:
		return formatFloat(rv.Float(), 32)
	case reflect.Float64:
		return formatFloat(rv.Float(), 64)
	}
	return "", false
}

// formatFloat is the shortest decimal that reads back as f at the given bit
// size, in plain notation; -0 is 0.
func formatFloat(f float64, bits int) (string, bool) {
	if math.IsNaN(f) || math.IsInf(f, 0) {
		return "", false
	}
	if f == 0 {
		return "0", true
	}
	return strconv.FormatFloat(f, 'f', -1, bits), true
}
