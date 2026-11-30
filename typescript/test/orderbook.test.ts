import { describe, expect, it } from "vitest";
import {
  type SteamOrderbookDepth,
  type SteamOrderbookLatestResponse,
  type SteamOrderbookTop,
  costToBuy,
  depthWithin,
  mid,
  proceedsToSell,
  spread,
  spreadPct,
} from "../src/index.js";
import { loadFixture } from "./support/loadFixture.js";

const steam = loadFixture<SteamOrderbookLatestResponse>("steam-latest");
// Fixture top: ask 172.84 (157 sell orders), bid 164.91 (7205 buy orders).
const awp = steam.items["AWP | Asiimov (Field-Tested)"];

const emptyDepth: SteamOrderbookDepth = {
  ask_levels: 0,
  bid_levels: 0,
  asks: { prices: [], volumes: [] },
  bids: { prices: [], volumes: [] },
};

describe("mid / spread / spreadPct", () => {
  it("computes from the fixture top-of-book", () => {
    expect(mid(awp.top)).toBe(168.875); // (172.84 + 164.91) / 2
    expect(spread(awp.top)).toBeCloseTo(7.93, 10);
    expect(spreadPct(awp.top)).toBeCloseTo(4.69578, 5); // 7.93 / 168.875 × 100
  });

  it("is null when a side is missing", () => {
    const askless: SteamOrderbookTop = { ask: null, ask_volume: null, bid: 164.91, bid_volume: 5 };
    const bidless: SteamOrderbookTop = { ask: 172.84, ask_volume: 5, bid: null, bid_volume: null };
    for (const top of [askless, bidless]) {
      expect(mid(top)).toBeNull();
      expect(spread(top)).toBeNull();
      expect(spreadPct(top)).toBeNull();
    }
  });

  it("spreadPct is null when the mid is 0", () => {
    const zero: SteamOrderbookTop = { ask: 0, ask_volume: 0, bid: 0, bid_volume: 0 };
    expect(mid(zero)).toBe(0);
    expect(spread(zero)).toBe(0);
    expect(spreadPct(zero)).toBeNull();
  });
});

describe("depthWithin", () => {
  it("sums per-level quantities within the FRACTION of the best price", () => {
    // asks <= 172.84 × 1.001 = 173.013 → the 172.84 level only (vol 2);
    // bids >= 164.91 × 0.999 = 164.745 → 164.91 (2) + 164.88 (2).
    expect(depthWithin(awp.depth, 0.001)).toEqual({ asks: 2, bids: 4 });
  });

  it("returns zeros for empty sides", () => {
    expect(depthWithin(emptyDepth, 0.05)).toEqual({ asks: 0, bids: 0 });
  });
});

describe("costToBuy / proceedsToSell", () => {
  it("walks the ask ladder with a partial second level", () => {
    // 2 × 172.84 + 1 × 176 = 521.68.
    const fill = costToBuy(awp.depth, 3);
    expect(fill.total).toBeCloseTo(521.68, 10);
    expect(fill.filled).toBe(3);
    expect(fill.avg_price).toBeCloseTo(173.89333, 5);
  });

  it("walks the bid ladder", () => {
    // 2 × 164.91 + 2 × 164.88 + 1 × 164.65 = 824.23.
    const fill = proceedsToSell(awp.depth, 5);
    expect(fill.total).toBeCloseTo(824.23, 10);
    expect(fill.filled).toBe(5);
    expect(fill.avg_price).toBeCloseTo(164.846, 5);
  });

  it("fills partially when the book exhausts", () => {
    const depth: SteamOrderbookDepth = {
      ask_levels: 2,
      bid_levels: 0,
      asks: { prices: [10, 11], volumes: [1, 2] },
      bids: { prices: [], volumes: [] },
    };
    expect(costToBuy(depth, 10)).toEqual({ total: 32, filled: 3, avg_price: 32 / 3 });
  });

  it("qty <= 0 and empty books yield a zero fill with null avg_price", () => {
    expect(costToBuy(awp.depth, 0)).toEqual({ total: 0, filled: 0, avg_price: null });
    expect(proceedsToSell(awp.depth, -3)).toEqual({ total: 0, filled: 0, avg_price: null });
    expect(costToBuy(emptyDepth, 5)).toEqual({ total: 0, filled: 0, avg_price: null });
    expect(proceedsToSell(emptyDepth, 5)).toEqual({ total: 0, filled: 0, avg_price: null });
  });

  it("floors a non-integer qty", () => {
    expect(costToBuy(awp.depth, 2.9).filled).toBe(2);
    expect(costToBuy(awp.depth, 2.9).total).toBeCloseTo(345.68, 10); // 2 × 172.84
  });

  it("guards against misaligned prices/volumes arrays", () => {
    const depth: SteamOrderbookDepth = {
      ask_levels: 3,
      bid_levels: 0,
      asks: { prices: [10, 11, 12], volumes: [1] }, // only one aligned level
      bids: { prices: [], volumes: [] },
    };
    expect(costToBuy(depth, 5)).toEqual({ total: 10, filled: 1, avg_price: 10 });
    expect(depthWithin(depth, 10)).toEqual({ asks: 1, bids: 0 });
  });
});
