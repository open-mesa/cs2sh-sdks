package cs2sh

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// irFixtures reads the fixture manifest (file -> operation id) from the IR.
func irFixtures(t *testing.T) map[string]string {
	t.Helper()
	raw, err := os.ReadFile("../spec/ir.json")
	if err != nil {
		t.Fatal(err)
	}
	var ir struct {
		Fixtures map[string]string `json:"fixtures"`
	}
	if err := json.Unmarshal(raw, &ir); err != nil {
		t.Fatal(err)
	}
	if len(ir.Fixtures) == 0 {
		t.Fatal("the IR lists no fixtures")
	}
	return ir.Fixtures
}

// pruneEmpty drops null values and empty arrays and objects, recursively, so
// a round trip is compared on content: the models leave an unset optional
// field out, where the wire may send null or an empty container.
func pruneEmpty(v any) any {
	switch x := v.(type) {
	case map[string]any:
		out := map[string]any{}
		for k, e := range x {
			if p := pruneEmpty(e); p != nil {
				out[k] = p
			}
		}
		if len(out) == 0 {
			return nil
		}
		return out
	case []any:
		if len(x) == 0 {
			return nil
		}
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = pruneEmpty(e)
		}
		return out
	}
	return v
}

// TestFixturesRoundTrip decodes every shared fixture into its operation's
// generated response type and encodes it again: nothing on the wire may be
// lost or changed (numbers compare numerically, ids above 2^53 by text).
func TestFixturesRoundTrip(t *testing.T) {
	for file, opID := range irFixtures(t) {
		t.Run(file, func(t *testing.T) {
			op, ok := conformanceOps[opID]
			if !ok {
				t.Fatalf("no operation %s", opID)
			}
			raw := loadFixture(t, file)
			resp := op.response()
			if err := json.Unmarshal(raw, resp); err != nil {
				t.Fatalf("decode into %T: %v", resp, err)
			}
			out, err := json.Marshal(resp)
			if err != nil {
				t.Fatalf("encode %T: %v", resp, err)
			}
			if path := findExtra(reflect.ValueOf(resp), "$"); path != "" {
				t.Errorf("%s: the IR models every fixture field, but %s landed in Extra", file, path)
			}
			want := pruneEmpty(decodeTree(t, raw))
			got := pruneEmpty(decodeTree(t, out))
			if !jsonEqual(got, want) {
				t.Errorf("%s does not survive a round trip through %T:\n%s", file, resp, firstDiff(got, want, ""))
			}
		})
	}
}

// findExtra returns the path of the first non-empty Extra map under v, or "".
func findExtra(v reflect.Value, path string) string {
	switch v.Kind() {
	case reflect.Pointer, reflect.Interface:
		if v.IsNil() {
			return ""
		}
		return findExtra(v.Elem(), path)
	case reflect.Struct:
		t := v.Type()
		for i := 0; i < t.NumField(); i++ {
			f := t.Field(i)
			if !f.IsExported() {
				continue
			}
			if f.Name == "Extra" {
				if v.Field(i).Len() > 0 {
					return path + fmt.Sprint(v.Field(i).MapKeys())
				}
				continue
			}
			if p := findExtra(v.Field(i), path+"."+f.Name); p != "" {
				return p
			}
		}
	case reflect.Slice:
		if v.Type().Elem().Kind() == reflect.Uint8 {
			return ""
		}
		for i := 0; i < v.Len(); i++ {
			if p := findExtra(v.Index(i), fmt.Sprintf("%s[%d]", path, i)); p != "" {
				return p
			}
		}
	case reflect.Map:
		for _, k := range v.MapKeys() {
			if p := findExtra(v.MapIndex(k), fmt.Sprintf("%s[%v]", path, k)); p != "" {
				return p
			}
		}
	}
	return ""
}

// firstDiff names the first path where two JSON trees differ.
func firstDiff(got, want any, path string) string {
	switch w := want.(type) {
	case map[string]any:
		g, ok := got.(map[string]any)
		if !ok {
			return path + ": not an object"
		}
		keys := make([]string, 0, len(w)+len(g))
		for k := range w {
			keys = append(keys, k)
		}
		for k := range g {
			if _, ok := w[k]; !ok {
				keys = append(keys, k)
			}
		}
		sort.Strings(keys)
		for _, k := range keys {
			if !jsonEqual(g[k], w[k]) {
				return firstDiff(g[k], w[k], path+"."+k)
			}
		}
	case []any:
		g, ok := got.([]any)
		if !ok || len(g) != len(w) {
			return path + ": array differs in kind or length"
		}
		for i := range w {
			if !jsonEqual(g[i], w[i]) {
				return firstDiff(g[i], w[i], fmt.Sprintf("%s[%d]", path, i))
			}
		}
	}
	gb, _ := json.Marshal(got)
	wb, _ := json.Marshal(want)
	return path + ": got " + truncate(string(gb)) + ", want " + truncate(string(wb))
}

// TestUnknownFieldsAtEveryDepth puts unknown keys on the root, a map entry, a
// map entry's map entry, a pointer object, a value object, and an array
// element, and checks each lands in the right Extra and is written back.
func TestUnknownFieldsAtEveryDepth(t *testing.T) {
	body := `{
		"response_time": "2026-11-30T12:00:00Z",
		"currency": "EUR",
		"root_new": {"a": [1, 2, {"b": null}]},
		"items": {
			"AK \u2605 \"x\"": {
				"market_hash_name": "AK \u2605 \"x\"",
				"item_new": 1.50,
				"buff": {"ask": 1.5, "buff_new": "s"},
				"variants": {
					"Phase 1": {"market_hash_name": "AK", "name": "AK | Phase 1", "display_name": "Phase 1", "version": "p9", "variant_new": true,
						"skinport": {"24h_history": {"price": null, "volume": 3, "window_new": []}}}
				}
			},
			"Plain": {"market_hash_name": "Plain"}
		},
		"errors": [{"item": "y", "code": "brand_new_code", "message": "m", "error_new": {"k": 1}}]
	}`
	var resp LatestPricesResponse
	if err := json.Unmarshal([]byte(body), &resp); err != nil {
		t.Fatal(err)
	}
	key := "AK \u2605 \"x\""
	item := resp.Items[key]
	checks := []struct {
		name  string
		extra map[string]json.RawMessage
		key   string
		want  string
	}{
		{"root", resp.Extra, "root_new", `{"a": [1, 2, {"b": null}]}`},
		{"map entry", item.Extra, "item_new", `1.50`},
		{"pointer object", item.Buff.Extra, "buff_new", `"s"`},
		{"nested map entry", item.Variants["Phase 1"].Extra, "variant_new", `true`},
		{"value object in pointer", item.Variants["Phase 1"].Skinport.History24h.Extra, "window_new", `[]`},
		{"array element", resp.Errors[0].Extra, "error_new", `{"k": 1}`},
	}
	for _, c := range checks {
		if got := string(c.extra[c.key]); got != c.want {
			t.Errorf("%s: Extra[%q] = %q, want %q", c.name, c.key, got, c.want)
		}
	}
	if len(resp.Items["Plain"].Extra) != 0 {
		t.Errorf("an entry without unknown keys got Extra %v", resp.Items["Plain"].Extra)
	}
	if resp.Errors[0].Code != "brand_new_code" || item.Variants["Phase 1"].Version != "p9" {
		t.Errorf("unknown enum values must decode as sent")
	}
	out, err := json.Marshal(&resp)
	if err != nil {
		t.Fatal(err)
	}
	if !jsonEqual(pruneEmpty(decodeTree(t, out)), pruneEmpty(decodeTree(t, []byte(body)))) {
		t.Errorf("round trip lost data:\n%s", out)
	}
}

func TestLargeIntegerKeepsEveryDigit(t *testing.T) {
	var resp SchemaResponse
	if err := json.Unmarshal(loadFixture(t, "schema.json"), &resp); err != nil {
		t.Fatal(err)
	}
	ids := resp.Items["Sticker | 00 Nation (Glitter) | Rio 2022"].IDs
	if ids == nil || ids.C5game == nil || *ids.C5game != 1057744043233132544 {
		t.Fatalf("c5game id lost digits: %+v", ids)
	}
	out, _ := json.Marshal(ids)
	if !strings.Contains(string(out), "1057744043233132544") {
		t.Errorf("re-encoded ids lost digits: %s", out)
	}
}

func TestDecodeNestedKeepsExtra(t *testing.T) {
	var e ItemError
	if err := decodeNested([]byte(`{"item":"x","code":"unknown_item","message":"m","hint":"h"}`), &e); err != nil {
		t.Fatal(err)
	}
	if string(e.Extra["hint"]) != `"h"` {
		t.Errorf("Extra = %v", e.Extra)
	}
}

func TestMarshalWithExtraOnEmptyKnownFields(t *testing.T) {
	v := LiveOptionsMetadata{Extra: map[string]json.RawMessage{"b": json.RawMessage(`2`), "a": json.RawMessage(`1`)}}
	out, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	if string(out) != `{"a":1,"b":2}` {
		t.Errorf("got %s", out)
	}
}

func TestOneOrMany(t *testing.T) {
	type body struct {
		M *OneOrMany[string] `json:"m,omitempty"`
	}
	cases := []struct {
		in   *OneOrMany[string]
		want string
	}{
		{nil, `{}`},
		{One("a"), `{"m":"a"}`},
		{Many("a"), `{"m":["a"]}`},
		{Many("a", "b"), `{"m":["a","b"]}`},
		{Many[string](), `{}`}, // an empty list is unset (R3): Many() is nil
	}
	for _, c := range cases {
		out, err := json.Marshal(body{c.in})
		if err != nil || string(out) != c.want {
			t.Errorf("marshal %v = %s, %v; want %s", c.in, out, err, c.want)
		}
		var back body
		if err := json.Unmarshal(out, &back); err != nil {
			t.Fatal(err)
		}
		if c.in != nil && (back.M.IsList() != c.in.IsList() || strings.Join(back.M.Values(), ",") != strings.Join(c.in.Values(), ",")) {
			t.Errorf("unmarshal %s = %+v", out, back.M)
		}
	}
}

func TestFollowBodyReplacesConstants(t *testing.T) {
	route := liveRoutes["/v1/live/csfloat/listings"]
	body, err := route.body(map[string]json.RawMessage{
		"listing_type": json.RawMessage(`"buy_now"`),
		"raw_response": json.RawMessage(`true`),
	})
	if err != nil {
		t.Fatal(err)
	}
	if got, want := string(body), `{"listing_type":"buy_now","raw_response":false}`; got != want {
		t.Errorf("follow body = %s; want %s (one raw_response key)", got, want)
	}
}

func TestOperationBody(t *testing.T) {
	op := &operation{id: "x", constants: []bodyConstant{{"raw_response", "false"}}, cursorField: "cursor"}
	cases := []struct {
		params any
		cursor string
		want   string
	}{
		{LiveSteamSearchParams{}, "", `{"raw_response":false}`},
		{LiveSteamSearchParams{Search: "ak"}, "", `{"search":"ak","raw_response":false}`},
		{LiveSteamSearchParams{Search: "ak", Cursor: "c1"}, "c1", `{"cursor":"c1"}`},
	}
	for _, c := range cases {
		b, err := op.body(c.params, c.cursor)
		if err != nil || string(b) != c.want {
			t.Errorf("body(%+v, %q) = %s, %v; want %s", c.params, c.cursor, b, err, c.want)
		}
	}
	plain := &operation{id: "y"}
	b, _ := plain.body(SalesParams{MarketHashName: "A", Cursor: "c"}, "c")
	if string(b) != `{"market_hash_name":"A","cursor":"c"}` {
		t.Errorf("an operation without a cursor field sends params as given: %s", b)
	}
}

func TestUsageErrorsWrapErrUsage(t *testing.T) {
	for _, err := range []error{ErrNoItems, ErrNoAPIKey, newUsageError("x %d", 1)} {
		if !errors.Is(err, ErrUsage) {
			t.Errorf("%v does not wrap ErrUsage", err)
		}
	}
	if errors.Is(ErrNoItems, ErrNoAPIKey) {
		t.Error("distinct usage errors must not match each other")
	}
	if !strings.HasPrefix(ErrNoAPIKey.Error(), "cs2sh: ") {
		t.Errorf("message %q", ErrNoAPIKey.Error())
	}
}

func TestStaleFixtureManifestEntry(t *testing.T) {
	for file := range irFixtures(t) {
		if _, err := fixtureFS.ReadFile("testdata/" + file); err != nil {
			t.Errorf("IR fixture %s is missing from testdata (run python3 ../shared/sync_fixtures.py): %v", file, err)
		}
	}
	entries, _ := fixtureFS.ReadDir("testdata")
	listed := irFixtures(t)
	for _, e := range entries {
		if _, ok := listed[e.Name()]; !ok && strings.HasSuffix(e.Name(), ".json") && !bytes.Contains([]byte(e.Name()), []byte("PROVENANCE")) {
			t.Errorf("testdata/%s is not in the IR fixture manifest", e.Name())
		}
	}
}
