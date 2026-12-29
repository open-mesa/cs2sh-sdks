package cs2sh

import "sort"

// Deref dereferences p, returning the zero value of T when p is nil. It is a
// convenience for the many optional and nullable fields in the models:
//
//	price := cs2sh.Deref(item.Buff.Ask) // 0 if buff has no ask
//
// Prefer an explicit nil check when you must distinguish "absent" from a real
// zero value; Deref collapses the two.
func Deref[T any](p *T) T {
	if p == nil {
		var zero T
		return zero
	}
	return *p
}

// DerefOr dereferences p, returning fallback when p is nil.
//
//	vol := cs2sh.DerefOr(item.Buff.AskVolume, 0)
func DerefOr[T any](p *T, fallback T) T {
	if p == nil {
		return fallback
	}
	return *p
}

// sortedKeys returns the keys of m in ascending order, for deterministic
// helper output.
func sortedKeys[V any](m map[string]V) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

// PriceCarrier is the closed interface over the two latest-price shapes that
// carry the per-source price objects: [Item] and [Variant]. Its method is
// unexported, so only those two types satisfy it; it lets [BestAsk] and
// [BestBid] accept either shape.
type PriceCarrier interface {
	sources() sourceSet
}

// sourceSet is a view over the per-source price pointers shared by Item
// and Variant.
type sourceSet struct {
	buff         *BuffSourcePrice
	youpin       *YoupinSourcePrice
	csfloat      *CSFloatSourcePrice
	skinport     *SkinportSourcePrice
	steam        *SteamSourcePrice
	c5game       *C5gameSourcePrice
	csmoney      *CSMoneySourcePrice
	csmoneyTrade *CSMoneyTradeSourcePrice
	lisskins     *LISSkinsSourcePrice
}

func (i Item) sources() sourceSet {
	return sourceSet{
		buff: i.Buff, youpin: i.Youpin, csfloat: i.CSFloat, skinport: i.Skinport,
		steam: i.Steam, c5game: i.C5game, csmoney: i.CSMoney,
		csmoneyTrade: i.CSMoneyTrade, lisskins: i.LISSkins,
	}
}

func (v Variant) sources() sourceSet {
	return sourceSet{
		buff: v.Buff, youpin: v.Youpin, csfloat: v.CSFloat, skinport: v.Skinport,
		steam: v.Steam, c5game: v.C5game, csmoney: v.CSMoney,
		csmoneyTrade: v.CSMoneyTrade, lisskins: v.LISSkins,
	}
}

// CS.MONEY Trade quotes use trade balance. Include them only on explicit request.
var askSources = []Source{SourceBuff, SourceYoupin, SourceCSFloat, SourceSkinport, SourceSteam, SourceC5game, SourceCSMoney, SourceLISSkins}
var bidSources = []Source{SourceBuff, SourceYoupin, SourceCSFloat, SourceSteam, SourceC5game, SourceCSMoney}

// quote is one source's ask, bid, and timestamps.
type quote struct {
	ask, bid               *float64
	updatedAt, collectedAt *string
}

// quote returns source s's prices, and false when its object is absent.
func (ss sourceSet) quote(s Source) (quote, bool) {
	switch s {
	case SourceBuff:
		if p := ss.buff; p != nil {
			return quote{p.Ask, p.Bid, p.UpdatedAt, p.CollectedAt}, true
		}
	case SourceYoupin:
		if p := ss.youpin; p != nil {
			return quote{p.Ask, p.Bid, p.UpdatedAt, p.CollectedAt}, true
		}
	case SourceCSFloat:
		if p := ss.csfloat; p != nil {
			return quote{p.Ask, p.Bid, p.UpdatedAt, p.CollectedAt}, true
		}
	case SourceSkinport:
		if p := ss.skinport; p != nil {
			return quote{p.Ask, nil, p.UpdatedAt, p.CollectedAt}, true
		}
	case SourceSteam:
		if p := ss.steam; p != nil {
			return quote{p.Ask, p.Bid, p.UpdatedAt, p.CollectedAt}, true
		}
	case SourceCSMoney:
		if p := ss.csmoney; p != nil {
			return quote{p.Ask, p.Bid, p.UpdatedAt, p.CollectedAt}, true
		}
	case SourceCSMoneyTrade:
		if p := ss.csmoneyTrade; p != nil {
			return quote{p.Ask, p.Bid, p.UpdatedAt, p.CollectedAt}, true
		}
	case SourceLISSkins:
		if p := ss.lisskins; p != nil {
			return quote{p.Ask, nil, p.UpdatedAt, p.CollectedAt}, true
		}
	case SourceC5game:
		if p := ss.c5game; p != nil {
			return quote{p.Ask, p.Bid, p.UpdatedAt, p.CollectedAt}, true
		}
	}
	return quote{}, false
}

// PriceEntry is one source's winning price as selected by the best-of
// helpers: the source, its price in the response's currency, and that
// source's own updated_at and collected_at (empty when the source omits them).
type PriceEntry struct {
	Source      Source
	Price       float64
	UpdatedAt   string
	CollectedAt string
}

// best scans srcs (defaults when empty) and keeps the price better is true
// for. Ties resolve to the earlier source in scan order.
func (ss sourceSet) best(srcs, defaults []Source, side func(quote) *float64, better func(a, b float64) bool) *PriceEntry {
	if len(srcs) == 0 {
		srcs = defaults
	}
	var out *PriceEntry
	for _, s := range srcs {
		q, ok := ss.quote(s)
		if !ok {
			continue
		}
		p := side(q)
		if p == nil {
			continue
		}
		if out == nil || better(*p, out.Price) {
			out = &PriceEntry{Source: s, Price: *p, UpdatedAt: Deref(q.updatedAt), CollectedAt: Deref(q.collectedAt)}
		}
	}
	return out
}

func (ss sourceSet) bestAskEntry(only []Source) *PriceEntry {
	return ss.best(only, askSources, func(q quote) *float64 { return q.ask }, func(a, b float64) bool { return a < b })
}

func (ss sourceSet) bestBidEntry(only []Source) *PriceEntry {
	return ss.best(only, bidSources, func(q quote) *float64 { return q.bid }, func(a, b float64) bool { return a > b })
}

func entryPrice(e *PriceEntry) *float64 {
	if e == nil {
		return nil
	}
	v := e.Price
	return &v
}

// BestAsk returns the lowest ask on an item or variant, or nil if none.
// By default it excludes SourceCSMoneyTrade, which uses trade balance.
func BestAsk(item PriceCarrier, sources ...Source) *float64 {
	return entryPrice(item.sources().bestAskEntry(sources))
}

// BestBid returns the highest bid on an item or variant, or nil if none.
// CS.MONEY Instant Sell is a cash bid. Pass SourceCSMoneyTrade explicitly for trade credit.
func BestBid(item PriceCarrier, sources ...Source) *float64 {
	return entryPrice(item.sources().bestBidEntry(sources))
}

// BestAskEntry returns the lowest-ask [PriceEntry] across the given sources
// (excluding trade balance by default). Ties resolve in [SourceValues] order. nil
// if no listed source has an ask.
func (i Item) BestAskEntry(sources ...Source) *PriceEntry {
	return i.sources().bestAskEntry(sources)
}

// BestBidEntry returns the highest-bid [PriceEntry] across the bid-bearing
// sources (excluding trade balance by default). Ties resolve in source order. nil if
// none qualify.
func (i Item) BestBidEntry(sources ...Source) *PriceEntry {
	return i.sources().bestBidEntry(sources)
}

// BestAskEntry returns the lowest-ask [PriceEntry] for a variant; see
// [Item.BestAskEntry].
func (v Variant) BestAskEntry(sources ...Source) *PriceEntry {
	return v.sources().bestAskEntry(sources)
}

// BestBidEntry returns the highest-bid [PriceEntry] for a variant; see
// [Item.BestBidEntry].
func (v Variant) BestBidEntry(sources ...Source) *PriceEntry {
	return v.sources().bestBidEntry(sources)
}

// GetVariant finds a variant by its stable version code (not its display
// name) and returns a copy, or nil if the item has no variant with that code.
// Variant keys are scanned in sorted order.
func GetVariant(item Item, code VersionCode) *Variant {
	for _, k := range sortedKeys(item.Variants) {
		if v := item.Variants[k]; v.Version == code {
			cp := v
			return &cp
		}
	}
	return nil
}
