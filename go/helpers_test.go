package cs2sh

import (
	"encoding/json"
	"fmt"
	"testing"
)

const (
	mhnAWP = "AWP | Asiimov (Field-Tested)"
	mhnM9  = "★ M9 Bayonet | Doppler (Factory New)"
)

func decodeLatest(t *testing.T) *LatestPricesResponse {
	t.Helper()
	var resp LatestPricesResponse
	if err := json.Unmarshal(loadFixture(t, "latest-prices.json"), &resp); err != nil {
		t.Fatalf("unmarshal latest-prices.json: %v", err)
	}
	return &resp
}

// rawLatestItem returns the fixture JSON object behind a base item so that a
// helper's expected answer can be derived from the wire instead of a captured
// price, which every recapture invalidates.
func rawLatestItem(t *testing.T, mhn string) any {
	t.Helper()
	raw := jsonPath(fixtureJSON(t, "latest-prices.json"), "items."+mhn)
	if raw == nil {
		t.Fatalf("fixture has no item %q", mhn)
	}
	return raw
}

// rawLatestVariant returns the fixture JSON object behind one variant.
func rawLatestVariant(t *testing.T, mhn, displayName string) any {
	t.Helper()
	raw := jsonPath(fixtureJSON(t, "latest-prices.json"), "items."+mhn+".variants."+displayName)
	if raw == nil {
		t.Fatalf("fixture has no variant %q on %q", displayName, mhn)
	}
	return raw
}

// containsSource reports whether list names s.
func containsSource(list []Source, s Source) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}

// rawBestOf scans the fixture object at root for the winning source over srcs,
// comparing field with better(). A tie keeps the incumbent, matching the
// helper's first-winner scan order. The entry carries the winner's own
// timestamps so callers can assert those came from the winning source.
func rawBestOf(t *testing.T, root any, field string, srcs []Source, better func(cand, cur float64) bool) *PriceEntry {
	t.Helper()
	var best *PriceEntry
	for _, s := range srcs {
		obj := jsonPath(root, string(s))
		if obj == nil {
			continue
		}
		price, ok := jsonPath(obj, field).(float64)
		if !ok {
			continue
		}
		if best != nil && !better(price, best.Price) {
			continue
		}
		updated, _ := jsonPath(obj, "updated_at").(string)
		collected, _ := jsonPath(obj, "collected_at").(string)
		best = &PriceEntry{Source: s, Price: price, UpdatedAt: updated, CollectedAt: collected}
	}
	return best
}

// rawBestAsk is the fixture's own lowest ask over srcs (excluding trade balance by default).
func rawBestAsk(t *testing.T, root any, srcs ...Source) *PriceEntry {
	t.Helper()
	if len(srcs) == 0 {
		srcs = askSources
	}
	return rawBestOf(t, root, "ask", srcs, func(cand, cur float64) bool { return cand < cur })
}

// rawBestBid is the fixture's own highest bid over srcs (every bid-bearing
// source by default).
func rawBestBid(t *testing.T, root any, srcs ...Source) *PriceEntry {
	t.Helper()
	if len(srcs) == 0 {
		srcs = bidSources
	}
	return rawBestOf(t, root, "bid", srcs, func(cand, cur float64) bool { return cand > cur })
}

// mustRawBest fails when the fixture carries no winner for a price the test
// needs, rather than letting the assertion degrade into a nil comparison.
func mustRawBest(t *testing.T, label string, e *PriceEntry) *PriceEntry {
	t.Helper()
	if e == nil {
		t.Fatalf("fixture carries no %s; this assertion needs a capture that has one", label)
	}
	return e
}

// wantEntry asserts a best-of entry matches the fixture-derived winner: the
// source, the price, and that WINNING source's own timestamps.
func wantEntry(t *testing.T, label string, got, want *PriceEntry) {
	t.Helper()
	switch {
	case want == nil && got != nil:
		t.Fatalf("%s = %+v, want nil (no source in the fixture qualifies)", label, got)
	case want == nil:
		return
	case got == nil:
		t.Fatalf("%s = nil, want %+v (fixture winner)", label, want)
	case *got != *want:
		t.Fatalf("%s = %+v, want %+v (fixture winner)", label, got, want)
	}
}

func TestMarketAndTradeQuotes(t *testing.T) {
	const name = "AK-47 | Redline (Field-Tested)"
	const knife = "★ Bayonet | Doppler (Factory New)"
	var cs, lis LatestPricesResponse
	if err := json.Unmarshal(loadFixture(t, "latest-csmoney.json"), &cs); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(loadFixture(t, "latest-lisskins.json"), &lis); err != nil {
		t.Fatal(err)
	}
	item := cs.Items[name]
	raw := jsonPath(fixtureJSON(t, "latest-csmoney.json"), "items."+name)
	wantFloatAt(t, BestBid(item), raw, "csmoney.bid")
	wantFloatAt(t, BestAsk(item), raw, "csmoney.ask")
	wantFloatAt(t, BestBid(item, SourceCSMoneyTrade), raw, "csmoney_trade.bid")
	wantFloatAt(t, BestAsk(item, SourceCSMoneyTrade), raw, "csmoney_trade.ask")
	item.CSMoney = nil
	wantNilFloatPtr(t, BestAsk(item))
	wantNilFloatPtr(t, BestBid(item))
	rawLis := fixtureJSON(t, "latest-lisskins.json")
	wantFloatAt(t, BestAsk(lis.Items[name]), rawLis, "items."+name+".lisskins.ask")
	wantNilFloatPtr(t, BestBid(lis.Items[name], SourceLISSkins))
	phase := lis.Items[knife].Variants["Phase 2"]
	wantFloatAt(t, BestAsk(phase), rawLis, "items."+knife+".variants.Phase 2.lisskins.ask")
}

func TestBestAsk(t *testing.T) {
	resp := decodeLatest(t)
	awp := resp.Items[mhnAWP]
	raw := rawLatestItem(t, mhnAWP)

	// The lowest ask across the default sources, whichever source is cheapest in
	// this capture.
	wantFloatPtr(t, BestAsk(awp), mustRawBest(t, "ask", rawBestAsk(t, raw)).Price)
	// Restricted to a single source, the answer is that source's own ask.
	wantFloatAt(t, BestAsk(awp, SourceBuff), raw, "buff.ask")
	wantFloatAt(t, BestAsk(awp, SourceSkinport), raw, "skinport.ask")
	// Restricted to a subset, the cheaper of the two.
	pair := mustRawBest(t, "csfloat/buff ask", rawBestAsk(t, raw, SourceCSFloat, SourceBuff))
	wantFloatPtr(t, BestAsk(awp, SourceCSFloat, SourceBuff), pair.Price)

	// An item with no source data yields nil.
	wantNilFloatPtr(t, BestAsk(Item{}))
}

func TestBestBidSkipsSkinport(t *testing.T) {
	resp := decodeLatest(t)
	awp := resp.Items[mhnAWP]
	raw := rawLatestItem(t, mhnAWP)

	// The highest bid across the bid-bearing sources, whichever source wins.
	wantFloatPtr(t, BestBid(awp), mustRawBest(t, "bid", rawBestBid(t, raw)).Price)
	wantFloatAt(t, BestBid(awp, SourceBuff), raw, "buff.bid")
	wantFloatAt(t, BestBid(awp, SourceYoupin), raw, "youpin.bid")

	// skinport is ask-only: it stays out of the bid-bearing vocabulary and
	// restricting BestBid to it is nil even though it has an ask.
	if containsSource(bidSources, SourceSkinport) {
		t.Fatal("skinport is ask-only and must stay out of bidSources")
	}
	wantNilFloatPtr(t, BestBid(awp, SourceSkinport))
	wantFloatAt(t, BestAsk(awp, SourceSkinport), raw, "skinport.ask")

	// csfloat is NOT ask-only: the wire carries its buy-order bid and the
	// vocabulary includes it.
	if !containsSource(bidSources, SourceCSFloat) {
		t.Fatal("csfloat carries buy-order bids and must be in bidSources")
	}
	wantFloatAt(t, awp.CSFloat.Bid, raw, "csfloat.bid")

	// An item whose only source is ask-only has no best bid.
	askOnly := Item{Skinport: &SkinportSourcePrice{Ask: ptrOf(50.0)}}
	wantNilFloatPtr(t, BestBid(askOnly))
	wantFloatPtr(t, BestAsk(askOnly), 50)
}

// TestCSFloatBidIsSelectable covers the csfloat buy-order bid end to end: the
// wire carries it, CSFloatSourcePrice decodes it, sourceSet.view projects it,
// and it can win BestBid outright.
func TestCSFloatBidIsSelectable(t *testing.T) {
	resp := decodeLatest(t)
	awp := resp.Items[mhnAWP]

	// The model decodes the wire bid.
	wantFloatAt(t, awp.CSFloat.Bid, rawLatestItem(t, mhnAWP), "csfloat.bid")

	// Every bid-bearing source reaches the helper layer.
	for _, s := range bidSources {
		probe := Item{
			Buff:    &BuffSourcePrice{Bid: ptrOf(1.0)},
			Youpin:  &YoupinSourcePrice{Bid: ptrOf(1.0)},
			CSFloat: &CSFloatSourcePrice{Bid: ptrOf(1.0)},
			Steam:   &SteamSourcePrice{Bid: ptrOf(1.0)},
			C5game:  &C5gameSourcePrice{Bid: ptrOf(1.0)},
			CSMoney: &CSMoneySourcePrice{Bid: ptrOf(1.0)},
		}
		if BestBid(probe, s) == nil {
			t.Fatalf("bid-bearing source %s is not projected by sourceSet.view", s)
		}
	}

	// The highest bid wins even when it is csfloat's.
	item := Item{
		Buff:    &BuffSourcePrice{Bid: ptrOf(10.0)},
		CSFloat: &CSFloatSourcePrice{Ask: ptrOf(50.0), Bid: ptrOf(20.0)},
	}
	wantFloatPtr(t, BestBid(item), 20)
	e := item.BestBidEntry()
	if e == nil || e.Source != SourceCSFloat || e.Price != 20 {
		t.Fatalf("BestBidEntry = %+v, want csfloat @ 20", e)
	}

}

func TestGetVariant(t *testing.T) {
	resp := decodeLatest(t)
	m9 := resp.Items[mhnM9]

	ruby := GetVariant(m9, VersionCodeRuby)
	if ruby == nil {
		t.Fatal("GetVariant(ruby) returned nil")
	}
	if ruby.Name != mhnM9+" | Ruby" {
		t.Fatalf("ruby.Name = %q", ruby.Name)
	}
	if ruby.DisplayName != "Ruby" || ruby.Version != "ruby" {
		t.Fatalf("ruby display/version = %q / %q", ruby.DisplayName, ruby.Version)
	}

	if p1 := GetVariant(m9, VersionCodeP1); p1 == nil || p1.DisplayName != "Phase 1" {
		t.Fatalf("GetVariant(p1) = %+v", p1)
	}

	// A code not present on this item returns nil.
	if v := GetVariant(m9, VersionCodeT1); v != nil {
		t.Fatalf("GetVariant(t1) should be nil, got %+v", v)
	}
	// An item with no variants returns nil.
	if v := GetVariant(resp.Items[mhnAWP], VersionCodeRuby); v != nil {
		t.Fatalf("GetVariant on a variant-less item should be nil, got %+v", v)
	}

	// The returned value is a copy: mutating it must not affect the response.
	ruby.Name = "MUTATED"
	again := GetVariant(m9, VersionCodeRuby)
	if again == nil || again.Name == "MUTATED" {
		t.Fatal("GetVariant must return a copy, not a reference into the response")
	}
}

func TestDeref(t *testing.T) {
	wantFloatPtr(t, ptrOf(Deref(ptrOf(3.5))), 3.5)
	if got := Deref((*float64)(nil)); got != 0 {
		t.Fatalf("Deref(nil float) = %v, want 0", got)
	}
	if got := Deref((*string)(nil)); got != "" {
		t.Fatalf("Deref(nil string) = %q, want empty", got)
	}
	if got := DerefOr((*int32)(nil), int32(-1)); got != -1 {
		t.Fatalf("DerefOr(nil, -1) = %d, want -1", got)
	}
	if got := DerefOr(ptrOf(int32(42)), int32(0)); got != 42 {
		t.Fatalf("DerefOr(42, 0) = %d, want 42", got)
	}
}

func ExampleDeref() {
	ask := ptrOf(12.5)
	var missing *float64
	fmt.Println(Deref(ask))     // present -> value
	fmt.Println(Deref(missing)) // nil -> zero value
	// Output:
	// 12.5
	// 0
}

func ExampleDerefOr() {
	var missing *int32
	fmt.Println(DerefOr(missing, int32(-1))) // nil -> fallback
	fmt.Println(DerefOr(ptrOf(int32(42)), int32(0)))
	// Output:
	// -1
	// 42
}

// TestBestAskEntry (B1): the entry helper reports the winning source, its price,
// and that source's own timestamps; ties resolve in canonical SourceValues() order.
func TestBestAskEntry(t *testing.T) {
	resp := decodeLatest(t)
	awp := resp.Items[mhnAWP]
	raw := rawLatestItem(t, mhnAWP)

	// The winner, its price, and the WINNING source's own timestamps (not the
	// response's) all come from the fixture.
	wantEntry(t, "BestAskEntry", awp.BestAskEntry(), mustRawBest(t, "ask", rawBestAsk(t, raw)))

	// Restricted to a single source.
	wantEntry(t, "BestAskEntry(buff)", awp.BestAskEntry(SourceBuff),
		mustRawBest(t, "buff ask", rawBestAsk(t, raw, SourceBuff)))

	// A tie resolves to the earlier source in canonical order (first winner).
	tied := Item{
		Buff:   &BuffSourcePrice{Ask: ptrOf(100.0)},
		Youpin: &YoupinSourcePrice{Ask: ptrOf(100.0)},
	}
	if e := tied.BestAskEntry(); e == nil || e.Source != SourceBuff {
		t.Fatalf("tie must resolve to buff (canonical order), got %+v", e)
	}

	// Agreement with BestAsk across every fixture item and variant.
	for _, mhn := range sortedKeys(resp.Items) {
		item := resp.Items[mhn]
		checkEntryAgreement(t, mhn, item.BestAskEntry(), BestAsk(item))
		checkEntryAgreement(t, mhn+" (bid)", item.BestBidEntry(), BestBid(item))
		for _, dn := range sortedKeys(item.Variants) {
			v := item.Variants[dn]
			checkEntryAgreement(t, mhn+"/"+dn, v.BestAskEntry(), BestAsk(v))
			checkEntryAgreement(t, mhn+"/"+dn+" (bid)", v.BestBidEntry(), BestBid(v))
		}
	}
}

// checkEntryAgreement asserts that an entry helper and its price-only twin
// agree on presence and price.
func checkEntryAgreement(t *testing.T, label string, e *PriceEntry, p *float64) {
	t.Helper()
	if (e == nil) != (p == nil) {
		t.Fatalf("%s: entry/price presence mismatch: entry=%+v price=%v", label, e, p)
	}
	if e != nil && e.Price != *p {
		t.Fatalf("%s: entry price %v != best price %v", label, e.Price, *p)
	}
}

// TestBestBidEntrySkinportIsAskOnly (B1): the bid entry never comes from
// skinport, an ask-only source, and restricting to it yields nil.
func TestBestBidEntrySkinportIsAskOnly(t *testing.T) {
	resp := decodeLatest(t)
	awp := resp.Items[mhnAWP]
	raw := rawLatestItem(t, mhnAWP)

	wantEntry(t, "BestBidEntry", awp.BestBidEntry(), mustRawBest(t, "bid", rawBestBid(t, raw)))
	if e := awp.BestBidEntry(SourceSkinport); e != nil {
		t.Fatalf("BestBidEntry(skinport) must be nil (ask-only), got %+v", e)
	}

	askOnly := Item{Skinport: &SkinportSourcePrice{Ask: ptrOf(50.0)}}
	if e := askOnly.BestBidEntry(); e != nil {
		t.Fatalf("an item with only ask-only sources has no bid entry, got %+v", e)
	}
}

// TestBestAskEntryOnVariantMethod (B1): Variant carries the same entry methods,
// and the entry timestamps are the winning source's.
func TestBestAskEntryOnVariantMethod(t *testing.T) {
	resp := decodeLatest(t)
	ruby := resp.Items[mhnM9].Variants["Ruby"]
	raw := rawLatestVariant(t, mhnM9, "Ruby")

	wantEntry(t, "Ruby BestAskEntry", ruby.BestAskEntry(), mustRawBest(t, "Ruby ask", rawBestAsk(t, raw)))
	wantEntry(t, "Ruby BestBidEntry", ruby.BestBidEntry(), mustRawBest(t, "Ruby bid", rawBestBid(t, raw)))
}

// TestBestAskAcceptsVariantViaPriceCarrier (B1): the free BestAsk/BestBid
// functions accept a Variant through the PriceCarrier interface.
func TestBestAskAcceptsVariantViaPriceCarrier(t *testing.T) {
	resp := decodeLatest(t)
	ruby := resp.Items[mhnM9].Variants["Ruby"]
	raw := rawLatestVariant(t, mhnM9, "Ruby")

	wantFloatPtr(t, BestAsk(ruby), mustRawBest(t, "Ruby ask", rawBestAsk(t, raw)).Price)
	wantFloatPtr(t, BestBid(ruby), mustRawBest(t, "Ruby bid", rawBestBid(t, raw)).Price)
	wantFloatAt(t, BestAsk(ruby, SourceC5game), raw, "c5game.ask")
}

// TestBestEntryNilWhenAbsent (B1): items and variants with no source data yield
// nil entries.
func TestBestEntryNilWhenAbsent(t *testing.T) {
	if e := (Item{}).BestAskEntry(); e != nil {
		t.Fatalf("empty Item BestAskEntry = %+v, want nil", e)
	}
	if e := (Item{}).BestBidEntry(); e != nil {
		t.Fatalf("empty Item BestBidEntry = %+v, want nil", e)
	}
	if e := (Variant{}).BestAskEntry(); e != nil {
		t.Fatalf("empty Variant BestAskEntry = %+v, want nil", e)
	}
	if e := (Variant{}).BestBidEntry(); e != nil {
		t.Fatalf("empty Variant BestBidEntry = %+v, want nil", e)
	}
}
