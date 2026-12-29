import { describe, expect, it } from "vitest";
import {
  type LatestPricesResponse,
  SOURCES,
  type SourcePriceSet,
  bestAsk,
  bestAskEntry,
  bestBid,
  bestBidEntry,
  getVariant,
} from "../src/index.js";
import {
  type JsonObject,
  expectNullAt,
  expectNumberAt,
  expectSameAt,
  fixtureJson,
  objectAt,
} from "./support/fixtureJson.js";
import { loadFixture } from "./support/loadFixture.js";
import { expectedBest, presentSources } from "./support/priceSets.js";

const latest = loadFixture<LatestPricesResponse>("latest-prices");
const rawLatest = fixtureJson("latest-prices");
const AWP = "AWP | Asiimov (Field-Tested)";
const USP = "USP-S | Printstream (Factory New)";
const M9 = "★ M9 Bayonet | Doppler (Factory New)";

/** The raw fixture price set for a base item. */
const rawItem = (mhn: string): JsonObject => objectAt(rawLatest, `items.${mhn}`);

/** Every raw price set in a latest-prices fixture: base items, then variants. */
function rawPriceSets(raw: JsonObject): JsonObject[] {
  const sets: JsonObject[] = [];
  for (const item of Object.values(objectAt(raw, "items"))) {
    sets.push(item as JsonObject);
    for (const variant of Object.values(((item as JsonObject).variants ?? {}) as JsonObject)) {
      sets.push(variant as JsonObject);
    }
  }
  return sets;
}

it("keeps CS.MONEY Trade opt-in and includes LIS-SKINS asks on variants", () => {
  const name = "AK-47 | Redline (Field-Tested)";
  const item = loadFixture<LatestPricesResponse>("latest-csmoney").items[name];
  const raw = objectAt(fixtureJson("latest-csmoney"), `items.${name}`);
  expectNumberAt(bestBid(item), raw, "csmoney.bid");
  expectNumberAt(bestAsk(item), raw, "csmoney.ask");
  expectNumberAt(bestBid(item, "csmoney_trade"), raw, "csmoney_trade.bid");
  expectNumberAt(bestAsk(item, "csmoney_trade"), raw, "csmoney_trade.ask");
  const trade = { csmoney_trade: item.csmoney_trade };
  expect(bestAsk(trade)).toBeNull();
  expect(bestBid(trade)).toBeNull();
  const lis = loadFixture<LatestPricesResponse>("latest-lisskins").items;
  const knife = "★ Bayonet | Doppler (Factory New)";
  const phase = getVariant(lis[knife], "p2");
  if (!phase) throw new Error("missing Phase 2");
  const data = fixtureJson("latest-lisskins");
  expectNumberAt(bestAsk(phase), data, `items.${knife}.variants.Phase 2.lisskins.ask`);
  expectNumberAt(bestAsk(lis[name]), data, `items.${name}.lisskins.ask`);
  expect(bestBid(lis[name], "lisskins")).toBeNull();
});

describe("bestAsk", () => {
  it("returns the lowest non-null ask across every source present", () => {
    const want = expectedBest(rawItem(AWP), "ask");
    expect(want).not.toBeNull();
    expect(bestAsk(latest.items[AWP])).toBe(want?.price);
  });

  it("skips a source whose ask is null", () => {
    // M9's skinport block is present but fully null, so it can never win.
    expectNullAt(latest.items[M9].skinport?.ask, rawItem(M9), "skinport.ask");
    const want = expectedBest(rawItem(M9), "ask");
    expect(want?.source).not.toBe("skinport");
    expect(bestAsk(latest.items[M9])).toBe(want?.price);
  });

  it("returns a specific source's ask when given a source", () => {
    for (const source of presentSources(rawItem(AWP))) {
      expectNumberAt(bestAsk(latest.items[AWP], source), rawItem(AWP), `${source}.ask`);
    }
  });
});

describe("bestBid", () => {
  it("returns the highest non-null bid across bid-bearing sources", () => {
    const want = expectedBest(rawItem(AWP), "bid");
    expect(want).not.toBeNull();
    expect(bestBid(latest.items[AWP])).toBe(want?.price);
  });

  it("ignores skinport, an ask-only source, even when asked explicitly", () => {
    expect(bestBid(latest.items[AWP], "skinport")).toBeNull();
    expect(bestBidEntry(latest.items[AWP], "skinport")).toBeNull();
  });

  it("reads csfloat's buy-order bid instead of treating it as ask-only", () => {
    expectNumberAt(bestBid(latest.items[AWP], "csfloat"), rawItem(AWP), "csfloat.bid");
  });

  it("lets a csfloat bid win outright when it is the highest", () => {
    // Built in memory: the fixture's csfloat bid does not currently top c5game.
    const item: SourcePriceSet = {
      buff: { ask: 100, bid: 90, updated_at: "buff-u", collected_at: "buff-c" },
      csfloat: { ask: 99, bid: 95, updated_at: "csfloat-u", collected_at: "csfloat-c" },
      c5game: { ask: 101, bid: 94, updated_at: "c5-u", collected_at: "c5-c" },
    };
    expect(bestBid(item)).toBe(95);
    expect(bestBidEntry(item)).toEqual({
      source: "csfloat",
      price: 95,
      updated_at: "csfloat-u",
      collected_at: "csfloat-c",
    });
  });

  it("returns null for a source whose bid is null or absent", () => {
    // M9's csfloat block carries an explicit null bid.
    expectNullAt(latest.items[M9].csfloat?.bid, rawItem(M9), "csfloat.bid");
    expect(bestBid(latest.items[M9], "csfloat")).toBeNull();
    // A source object with no bid key at all is equally empty-handed.
    expect(bestBid({ steam: { ask: 10, ask_volume: 1 } }, "steam")).toBeNull();
  });

  it("picks the max across bid sources, skipping null/absent", () => {
    const want = expectedBest(rawItem(M9), "bid");
    expect(want).not.toBeNull();
    expect(bestBid(latest.items[M9])).toBe(want?.price);
  });
});

describe("bestAskEntry / bestBidEntry", () => {
  it("returns the winning venue, price, and timestamps of the lowest ask", () => {
    const want = expectedBest(rawItem(AWP), "ask");
    expect(bestAskEntry(latest.items[AWP])).toEqual(want);
    // The timestamps are the WINNER's, not the item's or another source's.
    expectSameAt(
      bestAskEntry(latest.items[AWP])?.updated_at,
      rawItem(AWP),
      `${want?.source}.updated_at`,
    );
    expectSameAt(
      bestAskEntry(latest.items[AWP])?.collected_at,
      rawItem(AWP),
      `${want?.source}.collected_at`,
    );
  });

  it("returns the winning venue for the highest bid, ignoring ask-only sources", () => {
    const want = expectedBest(rawItem(AWP), "bid");
    expect(bestBidEntry(latest.items[AWP])).toEqual(want);
    expectSameAt(
      bestBidEntry(latest.items[AWP])?.collected_at,
      rawItem(AWP),
      `${want?.source}.collected_at`,
    );
    // Asking for the ask-only source explicitly is null.
    expect(bestBidEntry(latest.items[AWP], "skinport")).toBeNull();
  });

  it("returns a specific source's entry, or null when its price is absent", () => {
    expectNumberAt(bestAskEntry(latest.items[AWP], "buff")?.price, rawItem(AWP), "buff.ask");
    // M9 base skinport ask is null.
    expectNullAt(latest.items[M9].skinport?.ask, rawItem(M9), "skinport.ask");
    expect(bestAskEntry(latest.items[M9], "skinport")).toBeNull();
    // A steam block with no bid key yields no bid entry.
    expect(bestBidEntry({ steam: { ask: 10, ask_volume: 1 } }, "steam")).toBeNull();
  });

  it("returns null when no source has data", () => {
    expect(bestAskEntry({})).toBeNull();
    expect(bestBidEntry({})).toBeNull();
  });

  it("accepts variants and agrees with bestAsk/bestBid on every fixture price set", () => {
    const carriers: SourcePriceSet[] = [];
    for (const item of Object.values(latest.items)) {
      carriers.push(item);
      for (const variant of Object.values(item.variants ?? {})) {
        carriers.push(variant);
      }
    }
    const rawSets = rawPriceSets(rawLatest);
    expect(carriers.length).toBeGreaterThan(3); // items + M9 variants
    expect(carriers).toHaveLength(rawSets.length);
    carriers.forEach((carrier, i) => {
      expect(bestAskEntry(carrier)?.price ?? null).toBe(bestAsk(carrier));
      expect(bestBidEntry(carrier)?.price ?? null).toBe(bestBid(carrier));
      // Every set, base or variant, picks the winner the raw JSON implies.
      expect(bestAskEntry(carrier)).toEqual(expectedBest(rawSets[i], "ask"));
      expect(bestBidEntry(carrier)).toEqual(expectedBest(rawSets[i], "bid"));
    });
  });
});

describe("getVariant", () => {
  it("matches on the stable version code, not display_name", () => {
    const p1 = getVariant(latest.items[M9], "p1");
    expect(p1?.display_name).toBe("Phase 1");
    expect(p1?.version).toBe("p1");
    expect(getVariant(latest.items[M9], "ruby")?.display_name).toBe("Ruby");
  });

  it("returns null for an absent code or an item with no variants", () => {
    expect(getVariant(latest.items[M9], "t1")).toBeNull();
    expect(getVariant(latest.items[AWP], "p1")).toBeNull();
  });
});
