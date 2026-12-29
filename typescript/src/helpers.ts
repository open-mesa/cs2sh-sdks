/**
 * Best-of price helpers and variant lookup over latest-price items. Pure: no
 * I/O, and no money conversion; every price is in the response's `currency`.
 */
import type { Item, Source, Variant, VersionCode } from "./generated/types.js";

/** The price sources in their fixed emission order; best-of ties go to the earlier one. */
export const SOURCES: readonly Source[] = [
  "buff",
  "youpin",
  "csfloat",
  "skinport",
  "steam",
  "c5game",
  "csmoney",
  "csmoney_trade",
  "lisskins",
];

/** Sources with no buy orders or trade-in quotes. */
export const ASK_ONLY_SOURCES: readonly Source[] = ["skinport", "lisskins"];
/** Sources with bids, including CS.MONEY Instant Sell and trade-in credit. */
export const BID_SOURCES: readonly Source[] = SOURCES.filter((s) => !ASK_ONLY_SOURCES.includes(s));

/** Anything with the per-source price objects: a latest-prices {@link Item} or {@link Variant}. */
export type SourcePriceSet = Pick<Item, Source>;

/** The fields the helpers read from a per-source price object. */
interface PriceSlot {
  ask?: number | null;
  bid?: number | null;
  updated_at?: string | null;
  collected_at?: string | null;
}

const ASK_ONLY: ReadonlySet<string> = new Set<string>(ASK_ONLY_SOURCES);

function slotOf(item: SourcePriceSet, source: Source): PriceSlot | undefined {
  return (item[source] ?? undefined) as PriceSlot | undefined;
}

/**
 * One winning per-source price: the venue, the price, and that source's
 * timestamps. Returned by {@link bestAskEntry} and {@link bestBidEntry}.
 */
export interface PriceEntry {
  source: Source;
  price: number;
  updated_at: string | null;
  collected_at: string | null;
}

function entryOf(source: Source, slot: PriceSlot, price: number): PriceEntry {
  return {
    source,
    price,
    updated_at: slot.updated_at ?? null,
    collected_at: slot.collected_at ?? null,
  };
}

/**
 * Lowest-ask entry. With `source`, that source's ask entry (or `null`).
 * Without it, excludes trade balance; ties go to the earlier source in
 * {@link SOURCES}. `null` when no source has an ask.
 */
export function bestAskEntry(item: SourcePriceSet, source?: Source): PriceEntry | null {
  if (source) {
    const slot = slotOf(item, source);
    const ask = slot?.ask;
    return slot && ask != null ? entryOf(source, slot, ask) : null;
  }
  let best: PriceEntry | null = null;
  for (const src of SOURCES) {
    if (src === "csmoney_trade") continue;
    const slot = slotOf(item, src);
    const ask = slot?.ask;
    if (slot && ask != null && (best === null || ask < best.price)) {
      best = entryOf(src, slot, ask);
    }
  }
  return best;
}

/**
 * Highest bid, including CS.MONEY Instant Sell. Pass `csmoney_trade` explicitly
 * for trade-in credit. Skinport and LIS-SKINS have no bids.
 */
export function bestBidEntry(item: SourcePriceSet, source?: Source): PriceEntry | null {
  if (source) {
    if (ASK_ONLY.has(source)) {
      return null;
    }
    const slot = slotOf(item, source);
    const bid = slot?.bid;
    return slot && bid != null ? entryOf(source, slot, bid) : null;
  }
  let best: PriceEntry | null = null;
  for (const src of BID_SOURCES) {
    if (src === "csmoney_trade") continue;
    const slot = slotOf(item, src);
    const bid = slot?.bid;
    if (slot && bid != null && (best === null || bid > best.price)) {
      best = entryOf(src, slot, bid);
    }
  }
  return best;
}

/** Lowest non-null ask, of `source` or excluding trade balance by default; `null` if none. */
export function bestAsk(item: SourcePriceSet, source?: Source): number | null {
  return bestAskEntry(item, source)?.price ?? null;
}

/** Highest non-null bid, of `source` or excluding trade balance by default; `null` if none. */
export function bestBid(item: SourcePriceSet, source?: Source): number | null {
  return bestBidEntry(item, source)?.price ?? null;
}

/**
 * Find a variant by its stable `version` code (`"p2"`, `"ruby"`, `"t3"`), not
 * by display name. `null` when the item has no matching variant.
 */
export function getVariant(item: Item, code: VersionCode): Variant | null {
  for (const variant of Object.values(item.variants ?? {})) {
    if (variant.version === code) {
      return variant;
    }
  }
  return null;
}
