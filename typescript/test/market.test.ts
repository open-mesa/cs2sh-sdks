import { describe, expect, it } from "vitest";
import {
  type BuffMarketLatestResponse,
  type CSFloatBuyOrdersHistoryResponse,
  type CSFloatBuyOrdersLatestResponse,
  Client,
  type SteamOrderbookLatestResponse,
} from "../src/index.js";
import { expectSameAt, fixtureJson, objectAt } from "./support/fixtureJson.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch, error, json } from "./support/mockFetch.js";

const buffLatest = loadFixture<BuffMarketLatestResponse>("market-buff-latest");
const csfloatLatest = loadFixture<CSFloatBuyOrdersLatestResponse>("market-csfloat-latest");
const csfloatHistory = loadFixture<CSFloatBuyOrdersHistoryResponse>("market-csfloat-history-1d");
const rawCsfloatLatest = fixtureJson("market-csfloat-latest");
const rawCsfloatHistory = fixtureJson("market-csfloat-history-1d");
const M9 = "★ M9 Bayonet | Doppler (Factory New)";
const steamLatest = loadFixture<SteamOrderbookLatestResponse>("steam-latest");
const AK = "AK-47 | Case Hardened (Field-Tested)";
const FADE = "★ Bayonet | Fade (Factory New)";
const AWP = "AWP | Asiimov (Field-Tested)";
const USP = "USP-S | Printstream (Factory New)";

function makeClient() {
  const mock = createMockFetch();
  const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });
  return { mock, client };
}

describe("market.buff.latest", () => {
  it("GETs and parses base/float/fade buckets with avg_ask", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/market/buff/latest", buffLatest);

    const res = await client.market.buff.latest();

    expect(mock.lastCall().method).toBe("GET");
    expect(mock.lastCall().path).toBe("/v1/market/buff/latest");
    expect(res.currency).toBe("USD");

    const ak = res.items[AK];
    const base = ak.buckets?.[0];
    expect(base?.bucket_id).toBe("base");
    expect(base?.bucket_type).toBe("base");
    expect(base?.ask).toBe(205.2);
    expect(base?.avg_ask).toBe(209.77); // avg_ask, NOT mean_ask
    expect(base?.bid).toBe(197.06);
    expect(base?.ask_volume).toBe(1031);
    expect(base?.bid_volume).toBe(20);

    const float = ak.buckets?.[1];
    expect(float?.bucket_type).toBe("float");
    expect(float?.float).toEqual({ min: 0.15, max: 0.18 });
    expect(float?.avg_ask).toBe(229.78);
  });

  it("parses fade and float_fade ranges", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/market/buff/latest", buffLatest);

    const res = await client.market.buff.latest();
    const buckets = res.items[FADE].buckets ?? [];

    const fade = buckets.find((b) => b.bucket_type === "fade");
    expect(fade?.fade).toEqual({ min: 79, max: 90 });
    // float/fade fields are OMITEMPTY - a pure fade bucket has no float range.
    expect(fade?.float).toBeUndefined();

    const floatFade = buckets.find((b) => b.bucket_type === "float_fade");
    expect(floatFade?.float?.min).toEqual(expect.any(Number));
    expect(floatFade?.fade?.min).toEqual(expect.any(Number));
  });

  it("parses variant tiers keyed by display_name", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/market/buff/latest", buffLatest);

    const res = await client.market.buff.latest();
    const tier1 = res.items[AK].variants?.["Tier 1"];

    expect(tier1?.version).toBe("t1");
    expect(tier1?.name).toBe(`${AK} | Tier 1`);
    expect(tier1?.buckets.length ?? 0).toBeGreaterThan(0);
  });

  it("POSTs market/buff/history with the provided interval", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/market/buff/history", {
      response_time: "t",
      currency: "USD",
      start: "2026-05-12T00:00:00Z",
      end: "2026-05-19T00:00:00Z",
      interval: "1h",
      items: {},
    });

    await client.market.buff.history({
      items: [AK],
      start: "2026-05-12",
      end: "2026-05-19",
      interval: "1h",
    });

    const body = mock.lastCall().body as Record<string, unknown>;
    expect(mock.lastCall().path).toBe("/v1/market/buff/history");
    expect(body.interval).toBe("1h");
    expect(body.items).toEqual([AK]);
  });
});

describe("market.steam.latest", () => {
  it("GETs and parses columnar depth ladders + top totals + as_of", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/market/steam/latest", steamLatest);

    const res = await client.market.steam.latest();

    expect(mock.lastCall().method).toBe("GET");
    expect(mock.lastCall().path).toBe("/v1/market/steam/latest");
    expect(res.currency).toBe("USD");
    expect(res.as_of).toBe("2026-06-13T23:56:07.497Z");

    const item = res.items[AWP];
    expect(item.top.ask).toBe(172.84);
    expect(item.top.ask_volume).toBe(157);
    expect(item.top.bid).toBe(164.91);
    expect(item.top.bid_volume).toBe(7205);

    expect(item.depth.ask_levels).toBe(136);
    // columnar: prices[i] pairs with volumes[i].
    expect(item.depth.asks.prices).toHaveLength(item.depth.asks.volumes.length);
    expect(item.depth.asks.prices).toHaveLength(item.depth.ask_levels);
    expect(item.depth.asks.prices[0]).toBe(172.84);
    expect(item.depth.asks.volumes[0]).toBe(2);
    // bids descending, top of book equals top.bid.
    expect(item.depth.bids.prices[0]).toBe(164.91);
  });
});

describe("market.steam.history", () => {
  it("POSTs with the REQUIRED interval in the body", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      json({
        response_time: "t",
        currency: "USD",
        start: "2026-06-01T00:00:00Z",
        end: "2026-06-02T00:00:00Z",
        interval: "1h",
        items: {},
      }),
    );

    const res = await client.market.steam.history({
      items: [USP],
      start: "2026-06-01",
      end: "2026-06-02",
      interval: "1h",
    });

    const body = mock.lastCall().body as Record<string, unknown>;
    expect(mock.lastCall().path).toBe("/v1/market/steam/history");
    expect(body.interval).toBe("1h");
    expect(body.items).toEqual([USP]);
    expect(res.interval).toBe("1h");
  });
});

describe("market latest: currency query", () => {
  it("sends ?currency= on every market latest GET only when set", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/market/buff/latest", buffLatest);
    mock.on("GET", "/v1/market/steam/latest", steamLatest);
    mock.on("GET", "/v1/market/csfloat/latest", csfloatLatest);

    await client.market.buff.latest({ currency: "EUR" });
    await client.market.steam.latest({ currency: "JPY" });
    await client.market.csfloat.latest({ currency: "GBP" });
    await client.market.csfloat.latest();

    expect(mock.calls.map((c) => `${c.path}?${c.query}`)).toEqual([
      "/v1/market/buff/latest?currency=EUR",
      "/v1/market/steam/latest?currency=JPY",
      "/v1/market/csfloat/latest?currency=GBP",
      "/v1/market/csfloat/latest?",
    ]);
  });
});

describe("market.csfloat.latest", () => {
  it("parses base books, phase variants, and verbatim order conditions", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/market/csfloat/latest", csfloatLatest);

    const res = await client.market.csfloat.latest();

    expectSameAt(res.currency, rawCsfloatLatest, "currency");
    const ak = res.items[AK];
    const rawAk = objectAt(rawCsfloatLatest, `items.${AK}`);
    expectSameAt(ak.top_generic_bid, rawAk, "top_generic_bid");
    expectSameAt(ak.orders, rawAk, "orders");
    // Every order carries conditions; generic orders carry an empty object.
    for (const order of ak.orders ?? []) {
      expect(order.conditions).toBeTypeOf("object");
      if (order.kind === "generic") {
        expect(order.conditions).toEqual({});
      }
    }
    const mixed = ak.orders?.find((o) => o.kind === "mixed");
    expect(mixed?.conditions.paint_seeds?.length ?? 0).toBeGreaterThan(0);

    const variants = res.items[M9].variants ?? {};
    const rawVariants = objectAt(rawCsfloatLatest, `items.${M9}.variants`);
    expect(Object.keys(variants)).toEqual(Object.keys(rawVariants));
    for (const [display, variant] of Object.entries(variants)) {
      expect(variant.display_name).toBe(display);
      expect(variant.market_hash_name).toBe(M9);
      expectSameAt(variant, rawVariants, display);
    }
  });
});

describe("market.csfloat.history", () => {
  it("POSTs only the provided fields and parses bucketed books", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/market/csfloat/history", csfloatHistory);

    const res = await client.market.csfloat.history({
      items: [AK, M9],
      start: "2026-11-28",
      interval: "1d",
      currency: "EUR",
    });

    expect(mock.lastCall().path).toBe("/v1/market/csfloat/history");
    expect(mock.lastCall().body).toEqual({
      items: [AK, M9],
      start: "2026-11-28",
      interval: "1d",
      currency: "EUR",
    });
    expectSameAt(res.interval, rawCsfloatHistory, "interval");
    const ak = res.items[AK];
    const rawAk = objectAt(rawCsfloatHistory, `items.${AK}`);
    expect(ak.data).toHaveLength(ak.count);
    expectSameAt(ak.data[0], rawAk, "data.0");
    const blackPearl = res.items[M9].variants?.["Black Pearl"];
    expect(blackPearl?.version).toBe("blackpearl");
    expect(blackPearl?.data).toHaveLength(blackPearl?.count ?? -1);
  });

  it("sends only items when nothing else is set", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/market/csfloat/history", csfloatHistory);

    await client.market.csfloat.history({ items: [AK] });

    expect(mock.lastCall().body).toEqual({ items: [AK] });
  });

  it("folds an all-missing chunk as not_in_cache", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      json({ ...csfloatHistory, errors: undefined }),
      error(404, {
        error: "not_found",
        message: "no requested items found in csfloat buy-order history",
      }),
    );
    const items = Array.from({ length: 101 }, (_, i) => `item-${i}`);

    const res = await client.market.csfloat.history({ items });

    expect(res.errors).toEqual([
      {
        item: "item-100",
        code: "not_in_cache",
        message: "no requested items found in csfloat buy-order history",
      },
    ]);
    expect(Object.keys(res.items)).toEqual(Object.keys(csfloatHistory.items));
  });
});
