package cs2sh

import (
	"encoding/json"
	"math"
	"testing"
)

func decodeSteamLatest(t *testing.T) *SteamOrderbookLatestResponse {
	t.Helper()
	var resp SteamOrderbookLatestResponse
	if err := json.Unmarshal(loadFixture(t, "steam-latest.json"), &resp); err != nil {
		t.Fatalf("unmarshal steam-latest.json: %v", err)
	}
	return &resp
}

// Fixture facts (AWP | Asiimov (Field-Tested)): top ask 172.84 / bid 164.91;
// asks start [172.84 x2, 176 x1, ...]; bids start [164.91 x2, 164.88 x2,
// 164.65 x2, 164.5 x5, ...].

func TestOrderbookTopMidSpread(t *testing.T) {
	resp := decodeSteamLatest(t)
	top := resp.Items[mhnAWP].Top

	wantFloatPtr(t, top.Mid(), 168.875)
	if s := top.Spread(); s == nil || math.Abs(*s-7.93) > floatEpsilon {
		t.Fatalf("Spread = %v, want 7.93", s)
	}
	if p := top.SpreadPct(); p == nil || math.Abs(*p-4.695780903034793) > 1e-9 {
		t.Fatalf("SpreadPct = %v, want ~4.69578", p)
	}

	// A missing side nils all three; a zero mid nils the percentage.
	oneSided := SteamOrderbookTop{Ask: ptrOf(10.0)}
	if oneSided.Mid() != nil || oneSided.Spread() != nil || oneSided.SpreadPct() != nil {
		t.Fatal("one-sided top must yield nil mid/spread/spreadPct")
	}
	zeroMid := SteamOrderbookTop{Ask: ptrOf(5.0), Bid: ptrOf(-5.0)}
	if zeroMid.SpreadPct() != nil {
		t.Fatal("zero mid must yield nil SpreadPct")
	}
	if zeroMid.Spread() == nil {
		t.Fatal("zero mid still has a spread")
	}
}

func TestOrderbookDepthWithin(t *testing.T) {
	resp := decodeSteamLatest(t)
	depth := resp.Items[mhnAWP].Depth

	// 0.1% of best: asks <= 173.01284 -> the 172.84 level only (2 orders);
	// bids >= 164.74509 -> 164.91 x2 + 164.88 x2 (164.65 falls outside).
	got := depth.DepthWithin(0.001)
	if got.Asks != 2 || got.Bids != 4 {
		t.Fatalf("DepthWithin(0.001) = %+v, want {Asks:2 Bids:4}", got)
	}

	// Empty sides contribute 0.
	empty := SteamOrderbookDepth{}
	if got := empty.DepthWithin(0.05); got.Asks != 0 || got.Bids != 0 {
		t.Fatalf("empty depth DepthWithin = %+v, want zeros", got)
	}
}

func TestOrderbookCostToBuy(t *testing.T) {
	resp := decodeSteamLatest(t)
	depth := resp.Items[mhnAWP].Depth

	// 2 @ 172.84 + 1 @ 176 = 521.68, avg ~173.8933.
	fill := depth.CostToBuy(3)
	if fill.Filled != 3 {
		t.Fatalf("CostToBuy(3).Filled = %d, want 3", fill.Filled)
	}
	if math.Abs(fill.Total-521.68) > 1e-9 {
		t.Fatalf("CostToBuy(3).Total = %v, want 521.68", fill.Total)
	}
	if fill.AvgPrice == nil || math.Abs(*fill.AvgPrice-173.89333333333335) > 1e-9 {
		t.Fatalf("CostToBuy(3).AvgPrice = %v, want ~173.8933", fill.AvgPrice)
	}

	// qty <= 0 -> zero fill with nil average.
	if z := depth.CostToBuy(0); z.Filled != 0 || z.Total != 0 || z.AvgPrice != nil {
		t.Fatalf("CostToBuy(0) = %+v, want zero fill", z)
	}
	if z := depth.CostToBuy(-4); z.Filled != 0 || z.Total != 0 || z.AvgPrice != nil {
		t.Fatalf("CostToBuy(-4) = %+v, want zero fill", z)
	}
}

func TestOrderbookProceedsToSell(t *testing.T) {
	resp := decodeSteamLatest(t)
	depth := resp.Items[mhnAWP].Depth

	// 2 @ 164.91 + 2 @ 164.88 + 1 @ 164.65 = 824.23.
	fill := depth.ProceedsToSell(5)
	if fill.Filled != 5 {
		t.Fatalf("ProceedsToSell(5).Filled = %d, want 5", fill.Filled)
	}
	if math.Abs(fill.Total-824.23) > 1e-9 {
		t.Fatalf("ProceedsToSell(5).Total = %v, want 824.23", fill.Total)
	}
	if fill.AvgPrice == nil || math.Abs(*fill.AvgPrice-164.846) > 1e-9 {
		t.Fatalf("ProceedsToSell(5).AvgPrice = %v, want ~164.846", fill.AvgPrice)
	}
}

// TestOrderbookLadderPartialFill: when the book exhausts before qty, Filled
// reports what was actually available (partial fill), and an empty book yields
// a zero fill with nil AvgPrice.
func TestOrderbookLadderPartialFill(t *testing.T) {
	small := SteamOrderbookDepth{
		Asks: SteamOrderbookDepthSide{Prices: []float64{10, 11}, Volumes: []int64{1, 2}},
	}
	fill := small.CostToBuy(10)
	if fill.Filled != 3 {
		t.Fatalf("partial fill Filled = %d, want 3 (book exhausted)", fill.Filled)
	}
	if math.Abs(fill.Total-32) > floatEpsilon { // 10 + 2*11
		t.Fatalf("partial fill Total = %v, want 32", fill.Total)
	}

	empty := SteamOrderbookDepth{}
	if z := empty.CostToBuy(5); z.Filled != 0 || z.Total != 0 || z.AvgPrice != nil {
		t.Fatalf("empty book CostToBuy = %+v, want zero fill", z)
	}
	if z := empty.ProceedsToSell(5); z.Filled != 0 || z.AvgPrice != nil {
		t.Fatalf("empty book ProceedsToSell = %+v, want zero fill", z)
	}

	// Misaligned columnar arrays: only min(len(prices), len(volumes)) levels are
	// walked.
	skewed := SteamOrderbookDepth{
		Bids: SteamOrderbookDepthSide{Prices: []float64{9, 8, 7}, Volumes: []int64{1}},
	}
	if f := skewed.ProceedsToSell(5); f.Filled != 1 || f.Total != 9 {
		t.Fatalf("skewed side fill = %+v, want 1 @ 9", f)
	}
}
