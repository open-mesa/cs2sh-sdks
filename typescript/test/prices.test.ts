import { describe, expect, it } from "vitest";
import {
  Client,
  type HistoryResponse,
  type LatestPricesResponse,
  UsageError,
} from "../src/index.js";
import {
  expectAbsentAt,
  expectNullAt,
  expectNumberAt,
  expectSameAt,
  fixtureJson,
  jsonPath,
  objectAt,
} from "./support/fixtureJson.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch, json } from "./support/mockFetch.js";
import { presentSources } from "./support/priceSets.js";

const latest = loadFixture<LatestPricesResponse>("latest-prices");
const history = loadFixture<HistoryResponse>("history-1d");
const rawLatest = fixtureJson("latest-prices");
const rawHistory = fixtureJson("history-1d");
const latestEur = loadFixture<LatestPricesResponse>("latest-prices-eur");
const latestPartial = loadFixture<LatestPricesResponse>("latest-prices-partial");
const rawLatestPartial = fixtureJson("latest-prices-partial");
const AWP = "AWP | Asiimov (Field-Tested)";
const M9 = "★ M9 Bayonet | Doppler (Factory New)";

function makeClient() {
  const mock = createMockFetch();
  const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });
  return { mock, client };
}

describe("prices.latest", () => {
  it("issues a GET with no body when items are omitted", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/prices/latest", latest);

    const res = await client.prices.latestAll();

    const call = mock.lastCall();
    expect(call.method).toBe("GET");
    expect(call.path).toBe("/v1/prices/latest");
    expect(call.rawBody).toBeUndefined();
    expect(res.currency).toBe("USD");
    expect(Object.keys(res.items)).toContain(AWP);
  });

  it("parses dense base source objects", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/prices/latest", latest);

    const res = await client.prices.latestAll();
    const item = res.items[AWP];
    const raw = objectAt(rawLatest, `items.${AWP}`);

    // A dense base item carries every source object the API knows about.
    expect(presentSources(raw)).toEqual([
      "buff",
      "youpin",
      "csfloat",
      "skinport",
      "steam",
      "c5game",
    ]);

    expectNumberAt(item.buff?.ask, raw, "buff.ask");
    expectNumberAt(item.buff?.bid, raw, "buff.bid");
    expectNumberAt(item.youpin?.ask, raw, "youpin.ask");
    // csfloat carries a bid from its buy orders, but never a bid_volume.
    expectNumberAt(item.csfloat?.ask, raw, "csfloat.ask");
    expectNumberAt(item.csfloat?.bid, raw, "csfloat.bid");
    expect(jsonPath(raw, "csfloat.bid_volume")).toBeUndefined();
    expect((item.csfloat as { bid_volume?: unknown } | undefined)?.bid_volume).toBeUndefined();
    // skinport carries price windows with digit-leading keys.
    expectNumberAt(item.skinport?.["24h_history"]?.volume, raw, "skinport.24h_history.volume");
    expectNumberAt(item.skinport?.median_ask, raw, "skinport.median_ask");
    // c5game has a bid but no bid_volume (the type omits it).
    expectNumberAt(item.c5game?.bid, raw, "c5game.bid");
    expect(jsonPath(raw, "c5game.bid_volume")).toBeUndefined();
    expect((item.c5game as { bid_volume?: unknown } | undefined)?.bid_volume).toBeUndefined();
  });

  it("parses steam ask/bid and tolerates an older steam object with bid keys absent", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/prices/latest", latest);

    const res = await client.prices.latestAll();
    const steam = res.items[AWP].steam;
    const raw = objectAt(rawLatest, `items.${AWP}`);

    expectNumberAt(steam?.ask, raw, "steam.ask");
    expectNumberAt(steam?.ask_volume, raw, "steam.ask_volume");
    expectNumberAt(steam?.bid, raw, "steam.bid");
    expectNumberAt(steam?.bid_volume, raw, "steam.bid_volume");

    // Every steam field stays optional, so a capture from before steam carried
    // bids still parses with the keys simply missing.
    const older: LatestPricesResponse = {
      response_time: "t",
      currency: "USD",
      items: { X: { market_hash_name: "X", steam: { ask: 10, ask_volume: 1 } } },
    };
    expect(older.items.X.steam?.bid).toBeUndefined();
    expect(older.items.X.steam?.bid_volume).toBeUndefined();
  });

  it("parses sparse variants keyed by display_name", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/prices/latest", latest);

    const res = await client.prices.latestAll();
    const variants = res.items[M9].variants;
    const rawVariants = objectAt(rawLatest, `items.${M9}.variants`);

    expect(variants).toBeDefined();
    expect(Object.keys(variants ?? {})).toEqual(Object.keys(rawVariants));
    for (const [display, variant] of Object.entries(variants ?? {})) {
      const raw = objectAt(rawVariants, display);
      expect(variant.display_name).toBe(display);
      expectSameAt(variant.version, raw, "version");
      expectSameAt(variant.name, raw, "name");
      // The variant carries the BASE market_hash_name, not its own full name.
      expect(variant.market_hash_name).toBe(M9);
      // Variant source objects are sparse and their density changes as
      // collection coverage does, so mirror the fixture instead of freezing a list.
      expect(presentSources(variant)).toEqual(presentSources(raw));
    }

    // Explicit nulls survive on the base item rather than collapsing to undefined.
    expectNullAt(res.items[M9].skinport?.ask, rawLatest, `items.${M9}.skinport.ask`);
    expectNullAt(res.items[M9].csfloat?.bid, rawLatest, `items.${M9}.csfloat.bid`);
  });

  it("issues a POST with an {items} body when items are provided", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/prices/latest", latest);

    await client.prices.latest({ items: [AWP] });

    const call = mock.lastCall();
    expect(call.method).toBe("POST");
    expect(call.path).toBe("/v1/prices/latest");
    expect(call.body).toEqual({ items: [AWP] });
  });

  it("sends sources and currency in the POST body only when set", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/prices/latest", latestEur);

    const res = await client.prices.latest({
      items: [AWP],
      sources: ["buff", "steam"],
      currency: "EUR",
    });
    await client.prices.latest({ items: [AWP], sources: [] });

    expect(mock.calls[0].body).toEqual({
      items: [AWP],
      sources: ["buff", "steam"],
      currency: "EUR",
    });
    // An empty sources list means "all sources", so it is not sent at all.
    expect(mock.calls[1].body).toEqual({ items: [AWP] });
    // Prices arrive already converted; the envelope names the currency.
    expect(res.currency).toBe("EUR");
    expect(presentSources(res.items[AWP])).toEqual(["buff", "steam"]);
  });

  it("returns per-item errors beside the items that resolved", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/prices/latest", latestPartial);

    const res = await client.prices.latest({ items: [AWP, "Not A Real Item"] });

    expectSameAt(res.errors, rawLatestPartial, "errors");
    expect(Object.keys(res.items)).toEqual(Object.keys(objectAt(rawLatestPartial, "items")));
  });

  it("latestAll() forces the GET all-items dump", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/prices/latest", latest);

    await client.prices.latestAll();

    expect(mock.lastCall().method).toBe("GET");
  });

  it("latest([]) rejects with the typed empty-items UsageError before any fetch", async () => {
    const { mock, client } = makeClient();

    const err = await client.prices.latest({ items: [] }).then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBeInstanceOf(UsageError);
    expect((err as Error).message).toBe("items must hold at least one non-empty market_hash_name");
    expect(mock.calls).toHaveLength(0);
  });
});

describe("prices.history", () => {
  it("POSTs and parses OHLC buckets", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/prices/history", history);

    const res = await client.prices.history({
      items: [AWP],
      start: "2026-01-15",
      end: "2026-02-14",
      sources: ["buff", "csfloat"],
      interval: "1d",
    });

    expectSameAt(res.interval, rawHistory, "interval");
    expectSameAt(res.start, rawHistory, "start");
    expectSameAt(res.end, rawHistory, "end");
    const item = res.items[AWP];
    const rawItem = objectAt(rawHistory, `items.${AWP}`);
    expectNumberAt(item.count, rawItem, "count");
    expect(item.data).toHaveLength(item.count);

    const bucket0 = item.data[0];
    expectSameAt(bucket0.bucket, rawItem, "data.0.bucket");
    expectNumberAt(bucket0.buff?.open_ask, rawItem, "data.0.buff.open_ask");
    expectNumberAt(bucket0.buff?.sample_count, rawItem, "data.0.buff.sample_count");
    // csfloat OHLC has bid fields (buy orders) but never a bid_volume; the
    // oldest buckets predate that coverage and carry explicit nulls.
    expectNullAt(bucket0.csfloat?.open_bid, rawItem, "data.0.csfloat.open_bid");
    expectAbsentAt(bucket0.csfloat?.bid_volume, rawItem, "data.0.csfloat.bid_volume");
    // c5game has no bid_volume.
    expectAbsentAt(bucket0.c5game?.bid_volume, rawItem, "data.0.c5game.bid_volume");
  });

  it("passes currency through in the body", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/prices/history", history);

    await client.prices.history({ items: [AWP], start: "2026-01-15", currency: "AUD" });

    expect(mock.lastCall().body).toEqual({ items: [AWP], start: "2026-01-15", currency: "AUD" });
  });

  it("sends exactly the provided fields (no client-side defaults injected)", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/prices/history", history);

    await client.prices.history({ items: [AWP], start: "2026-01-15" });

    const body = mock.lastCall().body as Record<string, unknown>;
    expect(body).toEqual({ items: [AWP], start: "2026-01-15" });
    expect("interval" in body).toBe(false);
    expect("sources" in body).toBe(false);
    expect("end" in body).toBe(false);
  });
});

describe("prices: auto-chunking", () => {
  it("splits >100 items into 100/100/50 POSTs and merges results", async () => {
    const { mock, client } = makeClient();
    const items = Array.from({ length: 250 }, (_, i) => `item-${i}`);

    mock.queue(
      json({
        response_time: "first",
        currency: "USD",
        items: { a: { market_hash_name: "a" }, b: { market_hash_name: "b" } },
        errors: [{ item: "bad-0", code: "unknown_item", message: "x" }],
      }),
      json({
        response_time: "second",
        currency: "USD",
        items: { c: { market_hash_name: "c" } },
        errors: [{ item: "bad-1", code: "unknown_item", message: "y" }],
      }),
      json({
        response_time: "third",
        currency: "USD",
        items: { d: { market_hash_name: "d" } },
      }),
    );

    const res = await client.prices.latest({ items: items });

    // three POSTs sized 100 / 100 / 50
    expect(mock.calls).toHaveLength(3);
    expect(mock.calls.every((c) => c.method === "POST")).toBe(true);
    expect(mock.calls.map((c) => (c.body as { items: string[] }).items.length)).toEqual([
      100, 100, 50,
    ]);

    // merged items map
    expect(Object.keys(res.items).sort()).toEqual(["a", "b", "c", "d"]);
    // concatenated errors, in order
    expect(res.errors).toHaveLength(2);
    expect(res.errors?.map((e) => e.item)).toEqual(["bad-0", "bad-1"]);
    // first envelope wins for scalar fields
    expect(res.response_time).toBe("first");
    expect(res.currency).toBe("USD");
  });
});
