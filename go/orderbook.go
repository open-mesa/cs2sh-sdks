package cs2sh

// This file adds order-book math over the Steam depth models. All methods work
// on both latest items and history points, which share [SteamOrderbookTop] and
// [SteamOrderbookDepth].

// Mid returns the top-of-book midpoint (ask+bid)/2, or nil when either side is
// missing.
func (t SteamOrderbookTop) Mid() *float64 {
	if t.Ask == nil || t.Bid == nil {
		return nil
	}
	m := (*t.Ask + *t.Bid) / 2
	return &m
}

// Spread returns the top-of-book spread ask-bid, or nil when either side is
// missing.
func (t SteamOrderbookTop) Spread() *float64 {
	if t.Ask == nil || t.Bid == nil {
		return nil
	}
	s := *t.Ask - *t.Bid
	return &s
}

// SpreadPct returns the spread as a percentage of the midpoint,
// (ask-bid)/mid*100. nil when either side is missing or the midpoint is 0.
func (t SteamOrderbookTop) SpreadPct() *float64 {
	mid := t.Mid()
	spread := t.Spread()
	if mid == nil || spread == nil || *mid == 0 {
		return nil
	}
	p := *spread / *mid * 100
	return &p
}

// DepthWithin is the per-side order quantity within a price band around the
// best price, as returned by [SteamOrderbookDepth.DepthWithin].
type DepthWithin struct {
	Asks int
	Bids int
}

// DepthWithin sums per-level quantities within pct of the best price on each
// side: ask levels priced <= bestAsk*(1+pct) and bid levels priced >=
// bestBid*(1-pct). pct is a FRACTION (0.05 = 5%). An empty side contributes 0.
func (d SteamOrderbookDepth) DepthWithin(pct float64) DepthWithin {
	var out DepthWithin
	if n := sideLen(d.Asks); n > 0 {
		limit := d.Asks.Prices[0] * (1 + pct)
		for i := 0; i < n; i++ {
			if d.Asks.Prices[i] > limit {
				break // asks are ascending; nothing further qualifies
			}
			out.Asks += int(d.Asks.Volumes[i])
		}
	}
	if n := sideLen(d.Bids); n > 0 {
		limit := d.Bids.Prices[0] * (1 - pct)
		for i := 0; i < n; i++ {
			if d.Bids.Prices[i] < limit {
				break // bids are descending; nothing further qualifies
			}
			out.Bids += int(d.Bids.Volumes[i])
		}
	}
	return out
}

// LadderFill is the result of walking one side of the order ladder, as returned
// by [SteamOrderbookDepth.CostToBuy] and [SteamOrderbookDepth.ProceedsToSell].
// Filled is less than the requested quantity when the book exhausts (partial
// fill). AvgPrice is Total/Filled, nil when Filled is 0.
type LadderFill struct {
	Total    float64
	Filled   int
	AvgPrice *float64
}

// CostToBuy walks the ask ladder from the best (lowest) ask, filling up to qty
// units, and returns the total cost, units filled, and volume-weighted average
// price. A qty <= 0 returns a zero fill.
func (d SteamOrderbookDepth) CostToBuy(qty int) LadderFill {
	return ladderFill(d.Asks, qty)
}

// ProceedsToSell walks the bid ladder from the best (highest) bid, filling up
// to qty units, and returns the total proceeds, units filled, and
// volume-weighted average price. A qty <= 0 returns a zero fill.
func (d SteamOrderbookDepth) ProceedsToSell(qty int) LadderFill {
	return ladderFill(d.Bids, qty)
}

// sideLen returns the usable level count of a columnar side, guarding against
// prices/volumes arrays of different lengths.
func sideLen(s SteamOrderbookDepthSide) int {
	return min(len(s.Prices), len(s.Volumes))
}

// ladderFill walks side level by level (the wire order is already best-first on
// both sides), taking up to the remaining quantity at each level.
func ladderFill(side SteamOrderbookDepthSide, qty int) LadderFill {
	if qty <= 0 {
		return LadderFill{}
	}
	var fill LadderFill
	n := sideLen(side)
	for i := 0; i < n && fill.Filled < qty; i++ {
		take := int(side.Volumes[i])
		if remaining := qty - fill.Filled; take > remaining {
			take = remaining
		}
		fill.Total += float64(take) * side.Prices[i]
		fill.Filled += take
	}
	if fill.Filled > 0 {
		avg := fill.Total / float64(fill.Filled)
		fill.AvgPrice = &avg
	}
	return fill
}
