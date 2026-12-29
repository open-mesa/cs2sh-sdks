import { describe, expect, it } from "vitest";
import {
  ASK_ONLY_SOURCES,
  type ArchiveHistoryParams,
  BID_SOURCES,
  type CSFloatBuyOrder,
  type CSFloatHistoryParams,
  type Currency,
  type HealthStatus,
  type HistoryResponse,
  type LatestPricesParams,
  type LatestPricesResponse,
  type LiveCSFloatListingsParams,
  type LiveCapabilitiesParams,
  type LiveListing,
  type MarketLatestParams,
  type PricesHistoryParams,
  SOURCES,
  type SalesParams,
  type Source,
  type VersionCode,
  bestAsk,
  bestAskEntry,
  bestBid,
  bestBidEntry,
} from "../src/index.js";
import { expectNumberAt, fixtureJson, jsonPath, objectAt } from "./support/fixtureJson.js";
import { loadFixture } from "./support/loadFixture.js";

/**
 * Compile-time regression: `prices.history` takes the STRICT nine-source union for
 * `sources`, so a typo is a build error. This file is type-checked by
 * `tsc --noEmit` (tsconfig includes `test/`); before the fix `sources` was the
 * lenient `Source[]`, which would have made the `@ts-expect-error` below an
 * unused-directive failure.
 */
describe("PricesHistoryParams.sources strict union", () => {
  it("accepts the nine known sources and rejects unknown strings", () => {
    const ok: PricesHistoryParams = {
      items: ["x"],
      start: "2026-01-01",
      sources: [
        "buff",
        "youpin",
        "csfloat",
        "skinport",
        "steam",
        "c5game",
        "csmoney",
        "csmoney_trade",
        "lisskins",
      ],
    };
    expect(ok.sources).toHaveLength(9);

    // @ts-expect-error - "buf" is not a Source (strict union catches the typo).
    const bad: PricesHistoryParams = { items: ["x"], start: "2026-01-01", sources: ["buf"] };
    expect(bad.sources).toEqual(["buf"]);

    const all: Source[] = [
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
    expect(all).toHaveLength(9);
  });
});

describe("request currency and CSFloat interval are strict unions", () => {
  it("accepts the ten currencies and rejects anything else", () => {
    const all: Currency[] = ["AUD", "CAD", "CHF", "CNY", "EUR", "GBP", "JPY", "NZD", "SGD", "USD"];
    expect(all).toHaveLength(10);

    // @ts-expect-error: lowercase is not a Currency.
    const lower: MarketLatestParams = { currency: "eur" };
    // @ts-expect-error: unsupported currency.
    const unknown: LatestPricesParams = { items: ["x"], currency: "BTC" };
    // @ts-expect-error: latest prices sources are the strict nine.
    const badSource: LatestPricesParams = { items: ["x"], sources: ["steamdt"] };
    expect([lower, unknown, badSource]).toHaveLength(3);
  });

  it("accepts 1h/1d for CSFloat history and rejects other intervals", () => {
    const ok: CSFloatHistoryParams = { items: ["x"], interval: "1d" };
    expect(ok.interval).toBe("1d");
    // @ts-expect-error: 30m is a BUFF interval, not a CSFloat one.
    const bad: CSFloatHistoryParams = { items: ["x"], interval: "30m" };
    expect(bad.interval).toBe("30m");
  });
});

describe("response enums stay lenient", () => {
  it("parses an unseen currency and an unseen CSFloat order kind", () => {
    const res: LatestPricesResponse = { response_time: "t", currency: "XAU", items: {} };
    const order: CSFloatBuyOrder = { price: 1, quantity: 1, kind: "pattern_tier", conditions: {} };
    expect([res.currency, order.kind]).toEqual(["XAU", "pattern_tier"]);
  });

  it("widens an enum that is strict for callers at its response sites", () => {
    // PricesInterval and LiveListingType are request enums too, so the alias is
    // strict; the response fields that use them accept any string.
    const history: HistoryResponse = {
      response_time: "t",
      currency: "USD",
      start: "s",
      end: "e",
      interval: "2h",
      items: {},
    };
    const listingType: LiveListing["listing_type"] = "flash_sale";
    const version: VersionCode = "p9";
    const status: HealthStatus = "maintenance";
    expect([history.interval, listingType, version, status]).toEqual([
      "2h",
      "flash_sale",
      "p9",
      "maintenance",
    ]);
  });
});

describe("generated request enums are strict", () => {
  it("rejects unknown live listing types, sort fields, markets and sales currencies", () => {
    const ok: LiveCSFloatListingsParams = {
      listing_type: "auction",
      sort: { field: "price", direction: "asc" },
      market_hash_name: ["AK-47 | Redline (Field-Tested)", "M4A1-S | Printstream (Field-Tested)"],
    };
    expect(ok.listing_type).toBe("auction");

    // @ts-expect-error: flash_sale is not a LiveListingType.
    const badType: LiveCSFloatListingsParams = { listing_type: "flash_sale" };
    // @ts-expect-error: cheapest is not a LiveSortField.
    const badSort: LiveCSFloatListingsParams = { sort: { field: "cheapest" } };
    // @ts-expect-error: skinport has no live routes.
    const badMarket: LiveCapabilitiesParams = { market: "skinport" };
    // @ts-expect-error: sales take the strict Currency.
    const badCurrency: SalesParams = { market_hash_name: "x", currency: "usd" };
    // @ts-expect-error: archive history sources are the archive platforms, not price sources.
    const badPlatform: ArchiveHistoryParams = { items: ["x"], start: "s", sources: ["steam"] };
    expect([badType, badSort, badMarket, badCurrency, badPlatform]).toHaveLength(5);
  });
});

describe("best-of helpers take the strict Source union", () => {
  const AWP = "AWP | Asiimov (Field-Tested)";
  const latest = loadFixture<LatestPricesResponse>("latest-prices");
  const rawLatest = fixtureJson("latest-prices");
  const item = latest.items[AWP];
  const rawItem = objectAt(rawLatest, `items.${AWP}`);

  it("accepts the nine sources and rejects internal/unknown strings", () => {
    expectNumberAt(bestAsk(item, "buff"), rawItem, "buff.ask");
    expectNumberAt(bestBidEntry(item, "c5game")?.price, rawItem, "c5game.bid");

    // @ts-expect-error - "steamdt" is internal-only, not a Source.
    bestAsk(item, "steamdt");
    // @ts-expect-error - bestBid takes the strict nine-source union.
    bestBid(item, "steamdt");
    // @ts-expect-error - the entry helpers are strict too.
    bestAskEntry(item, "steamdt");
    // @ts-expect-error - the entry helpers are strict too.
    bestBidEntry(item, "steamdt");
  });

  it("distinguishes the two ask-only sources", () => {
    expect(ASK_ONLY_SOURCES).toEqual(["skinport", "lisskins"]);
    expect(BID_SOURCES).toEqual([
      "buff",
      "youpin",
      "csfloat",
      "steam",
      "c5game",
      "csmoney",
      "csmoney_trade",
    ]);
    // The two sets partition SOURCES: every source is bid-bearing or ask-only.
    expect([...BID_SOURCES, ...ASK_ONLY_SOURCES].sort()).toEqual([...SOURCES].sort());
  });

  it("treats csfloat as bid-bearing, with a bid but no bid_volume", () => {
    expect(BID_SOURCES).toContain("csfloat");
    expect(ASK_ONLY_SOURCES).not.toContain("csfloat");

    // The wire agrees: csfloat buy orders give a bid and never a bid_volume.
    expectNumberAt(bestBid(item, "csfloat"), rawItem, "csfloat.bid");
    expect(jsonPath(rawItem, "csfloat.bid_volume")).toBeUndefined();

    // A bid requires both source support and a quote.
    for (const source of SOURCES) {
      const askOnly = ASK_ONLY_SOURCES.includes(source);
      expect(bestBid(item, source) === null).toBe(
        askOnly || typeof jsonPath(rawItem, `${source}.bid`) !== "number",
      );
    }
  });
});
