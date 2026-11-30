/**
 * Pure, side-effect-free depth math over the Steam orderbook models
 * (`SteamOrderbookTop` / `SteamOrderbookDepth`) - usable on both latest items
 * and history points.
 *
 * Depth is columnar: `prices[i]` pairs with `volumes[i]` (per-level quantity,
 * not cumulative; asks ascending, bids descending). Every function guards
 * against index misalignment by walking only `min(prices.length,
 * volumes.length)` levels.
 */
import type {
  SteamOrderbookDepth,
  SteamOrderbookDepthSide,
  SteamOrderbookTop,
} from "./generated/types.js";

/**
 * Midpoint `(ask + bid) / 2`. `null` when either side of the top is missing.
 */
export function mid(top: SteamOrderbookTop): number | null {
  if (top.ask == null || top.bid == null) {
    return null;
  }
  return (top.ask + top.bid) / 2;
}

/**
 * Absolute spread `ask - bid`. `null` when either side of the top is missing.
 */
export function spread(top: SteamOrderbookTop): number | null {
  if (top.ask == null || top.bid == null) {
    return null;
  }
  return top.ask - top.bid;
}

/**
 * Spread as a percentage of the midpoint: `(ask - bid) / mid × 100`. `null`
 * when either side is missing or the midpoint is 0.
 */
export function spreadPct(top: SteamOrderbookTop): number | null {
  const m = mid(top);
  const s = spread(top);
  if (m == null || s == null || m === 0) {
    return null;
  }
  return (s / m) * 100;
}

/** Per-side level-quantity sums returned by {@link depthWithin}. */
export interface DepthWithin {
  asks: number;
  bids: number;
}

/** Number of aligned levels on a side (columnar index-misalignment guard). */
function levelCount(side: SteamOrderbookDepthSide): number {
  return Math.min(side.prices.length, side.volumes.length);
}

/**
 * Sum the per-level quantities within `pct` of the best price on each side:
 * asks priced `<= bestAsk × (1 + pct)` and bids priced `>= bestBid × (1 - pct)`.
 * `pct` is a FRACTION (`0.05` = 5%). An empty side sums to 0.
 */
export function depthWithin(depth: SteamOrderbookDepth, pct: number): DepthWithin {
  const out: DepthWithin = { asks: 0, bids: 0 };

  const askLevels = levelCount(depth.asks);
  if (askLevels > 0) {
    const limit = depth.asks.prices[0] * (1 + pct);
    for (let i = 0; i < askLevels; i++) {
      if (depth.asks.prices[i] <= limit) {
        out.asks += depth.asks.volumes[i];
      }
    }
  }

  const bidLevels = levelCount(depth.bids);
  if (bidLevels > 0) {
    const limit = depth.bids.prices[0] * (1 - pct);
    for (let i = 0; i < bidLevels; i++) {
      if (depth.bids.prices[i] >= limit) {
        out.bids += depth.bids.volumes[i];
      }
    }
  }

  return out;
}

/** Result of a ladder walk ({@link costToBuy} / {@link proceedsToSell}). */
export interface LadderFill {
  /** Total money for the filled quantity, in the response currency. */
  total: number;
  /** Quantity actually filled; `< qty` when the book exhausts. */
  filled: number;
  /** Volume-weighted average price `total / filled`; `null` when `filled` is 0. */
  avg_price: number | null;
}

/**
 * Walk one side of the ladder for `qty` units. Non-integer quantities floor;
 * `qty <= 0` yields a zero fill. Partial fill when the book exhausts.
 */
function walkLadder(side: SteamOrderbookDepthSide, qty: number): LadderFill {
  const want = Math.floor(Math.max(qty, 0));
  const levels = levelCount(side);

  let total = 0;
  let filled = 0;
  for (let i = 0; i < levels && filled < want; i++) {
    const take = Math.min(side.volumes[i], want - filled);
    if (take > 0) {
      total += take * side.prices[i];
      filled += take;
    }
  }

  return { total, filled, avg_price: filled > 0 ? total / filled : null };
}

/**
 * Cost of market-buying `qty` units by walking the asks (ascending). Returns
 * `{ total, filled, avg_price }`; `filled < qty` when the book exhausts.
 */
export function costToBuy(depth: SteamOrderbookDepth, qty: number): LadderFill {
  return walkLadder(depth.asks, qty);
}

/**
 * Proceeds of market-selling `qty` units by walking the bids (descending).
 * Returns `{ total, filled, avg_price }`; `filled < qty` when the book exhausts.
 */
export function proceedsToSell(depth: SteamOrderbookDepth, qty: number): LadderFill {
  return walkLadder(depth.bids, qty);
}
