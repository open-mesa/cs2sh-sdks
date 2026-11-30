import { describe, expect, it } from "vitest";
import {
  type ArchiveBuffResponse,
  type ArchiveCSFloatResponse,
  type ArchiveHistoryResponse,
  type ArchiveSteamResponse,
  type ArchiveYoupinResponse,
  Client,
} from "../src/index.js";
import {
  expectNumberAt,
  expectSameAt,
  fixtureJson,
  jsonPath,
  objectAt,
} from "./support/fixtureJson.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch, error, json } from "./support/mockFetch.js";

const archiveHistory = loadFixture<ArchiveHistoryResponse>("archive-history-1d.default");
const archiveCsfloat = loadFixture<ArchiveCSFloatResponse>("archive-csfloat.default");
const archiveSteam = loadFixture<ArchiveSteamResponse>("archive-steam-1h");
const archiveSteam1d = loadFixture<ArchiveSteamResponse>("archive-steam-1d");
const archiveBuff = loadFixture<ArchiveBuffResponse>("archive-buff");
const archiveYoupin = loadFixture<ArchiveYoupinResponse>("archive-youpin");
const rawSteam1d = fixtureJson("archive-steam-1d");
const rawBuff = fixtureJson("archive-buff");
const rawYoupin = fixtureJson("archive-youpin");
const USP = "USP-S | Printstream (Factory New)";
const AWP = "AWP | Asiimov (Field-Tested)";
const M9 = "★ M9 Bayonet | Doppler (Factory New)";

function makeClient() {
  const mock = createMockFetch();
  const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });
  return { mock, client };
}

describe("archive.history", () => {
  it("POSTs platform sources and parses aggregate buckets", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/archive/history", archiveHistory);

    const res = await client.archive.history({
      items: [USP],
      start: "2023-01-01",
      end: "2026-06-16",
      sources: ["aggregate"],
      interval: "1d",
    });

    expect(mock.lastCall().path).toBe("/v1/archive/history");
    expect(mock.lastCall().body).toEqual({
      items: [USP],
      start: "2023-01-01",
      end: "2026-06-16",
      sources: ["aggregate"],
      interval: "1d",
    });

    expect(res.interval).toBe("1d");
    const bucket0 = res.items[USP].data[0];
    expect(bucket0.aggregate?.ask).toBe(156.5);
    expect(bucket0.aggregate?.bid_volume).toBe(22);
    expect(bucket0.aggregate?.sample_count).toBe(1);
    // hourly_volume / total_supply are aggregate-only and may be present-but-null.
    expect(bucket0.aggregate?.hourly_volume).toBeNull();
    expect(bucket0.aggregate?.total_supply).toBeNull();
  });

  it("sends only the provided fields", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/archive/history", archiveHistory);

    await client.archive.history({ items: [USP], start: "2023-01-01" });

    const body = mock.lastCall().body as Record<string, unknown>;
    expect(body).toEqual({ items: [USP], start: "2023-01-01" });
    expect("sources" in body).toBe(false);
    expect("interval" in body).toBe(false);
  });
});

describe("archive.csfloat", () => {
  it("POSTs (no interval) and parses daily average buckets", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/archive/csfloat", archiveCsfloat);

    const res = await client.archive.csfloat({
      items: [USP],
      start: "2024-01-01",
      end: "2026-06-16",
    });

    expect(mock.lastCall().path).toBe("/v1/archive/csfloat");
    expect(mock.lastCall().body).toEqual({
      items: [USP],
      start: "2024-01-01",
      end: "2026-06-16",
    });

    // csfloat response has NO interval field.
    expect("interval" in res).toBe(false);
    const bucket0 = res.items[USP].data[0];
    expect(bucket0.date).toBe("2022-08-08");
    expect(bucket0.price).toBe(1350);
    expect(bucket0.volume).toBe(1);
  });

  it("omits start when the caller does not provide it", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/archive/csfloat", archiveCsfloat);

    await client.archive.csfloat({ items: [USP] });

    const body = mock.lastCall().body as Record<string, unknown>;
    expect(body).toEqual({ items: [USP] });
    expect("start" in body).toBe(false);
  });
});

describe("archive.steam", () => {
  it("POSTs with a required interval and parses median/volume buckets", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/archive/steam", archiveSteam);

    const res = await client.archive.steam({
      items: [USP],
      start: "2026-05-14",
      end: "2026-06-14",
      interval: "1h",
    });

    const body = mock.lastCall().body as Record<string, unknown>;
    expect(mock.lastCall().path).toBe("/v1/archive/steam");
    expect(body.interval).toBe("1h");
    expect(body.items).toEqual([USP]);

    expect(res.interval).toBe("1h");
    const item = res.items[USP];
    expect(item.count).toBe(135);
    expect(item.data[0].bucket).toBe("2026-05-14T14:00:00Z");
    expect(item.data[0].price).toBe(175.49);
    expect(item.data[0].volume).toBe(1);
    // archive/steam items never carry variants.
    expect("variants" in item).toBe(false);
  });

  it("parses raw_price, Steam's three-decimal median that price rounds", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/archive/steam", archiveSteam1d);

    const res = await client.archive.steam({
      items: [AWP],
      start: "2026-10-01",
      interval: "1d",
      currency: "USD",
    });

    expect(mock.lastCall().body).toEqual({
      items: [AWP],
      start: "2026-10-01",
      interval: "1d",
      currency: "USD",
    });
    const rawData = objectAt(rawSteam1d, `items.${AWP}`);
    res.items[AWP].data.forEach((bucket, i) => {
      expectNumberAt(bucket.raw_price, rawData, `data.${i}.raw_price`);
      expect(bucket.price).toBe(Math.round((bucket.raw_price ?? 0) * 100) / 100);
    });
  });
});

describe("archive.buff", () => {
  it("POSTs only the provided fields and parses sale points and variants", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/archive/buff", archiveBuff);

    const res = await client.archive.buff({ items: [AWP, M9], currency: "CNY" });

    expect(mock.lastCall().path).toBe("/v1/archive/buff");
    expect(mock.lastCall().body).toEqual({ items: [AWP, M9], currency: "CNY" });
    expectSameAt(res.currency, rawBuff, "currency");
    const awp = res.items[AWP];
    expect(awp.data).toHaveLength(awp.count);
    expectSameAt(awp.data[0], rawBuff, `items.${AWP}.data.0`);
    const rawVariants = objectAt(rawBuff, `items.${M9}.variants`);
    const variants = res.items[M9].variants ?? {};
    expect(Object.keys(variants)).toEqual(Object.keys(rawVariants));
    for (const [display, variant] of Object.entries(variants)) {
      expect(variant.display_name).toBe(display);
      expect(variant.data).toHaveLength(variant.count);
    }
  });
});

describe("archive.youpin", () => {
  it("POSTs only the provided fields and keys each series by interval", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/archive/youpin", archiveYoupin);

    const res = await client.archive.youpin({
      items: [AWP],
      start: "2026-11-27",
      end: "2026-11-30",
    });

    expect(mock.lastCall().path).toBe("/v1/archive/youpin");
    expect(mock.lastCall().body).toEqual({ items: [AWP], start: "2026-11-27", end: "2026-11-30" });
    const intervals = res.items[AWP].intervals;
    expect(Object.keys(intervals)).toEqual(
      Object.keys(objectAt(rawYoupin, `items.${AWP}.intervals`)),
    );
    for (const [key, series] of Object.entries(intervals)) {
      expect(series.data).toHaveLength(series.count);
      expectSameAt(series.data[0], rawYoupin, `items.${AWP}.intervals.${key}.data.0`);
    }
    const phase = res.items[M9].variants?.["Black Pearl"];
    expect(phase?.version).toBe("blackpearl");
    expect(Object.keys(phase?.intervals ?? {})).toEqual(
      Object.keys(objectAt(rawYoupin, `items.${M9}.variants.Black Pearl.intervals`)),
    );
  });

  it("keeps an interval key it has never seen", async () => {
    const { mock, client } = makeClient();
    const series = { count: 1, data: [{ bucket: "b", time: "t", price: 1.5 }] };
    mock.on("POST", "/v1/archive/youpin", {
      ...archiveYoupin,
      items: { X: { market_hash_name: "X", intervals: { "30m": series } } },
    });

    const res = await client.archive.youpin({ items: ["X"] });

    // Not an IR interval, so not in the type, but kept like any unknown field.
    expect((res.items.X.intervals as Record<string, unknown>)["30m"]).toEqual(series);
  });

  it("folds an all-missing chunk as not_in_archive", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      json(archiveYoupin),
      error(404, { error: "not_found", message: "no requested items found in archive" }),
    );
    const items = Array.from({ length: 101 }, (_, i) => `item-${i}`);

    const res = await client.archive.youpin({ items });

    expect(res.errors?.[(res.errors?.length ?? 0) - 1]).toEqual({
      item: "item-100",
      code: "not_in_archive",
      message: "no requested items found in archive",
    });
    expect(jsonPath(res, `items.${AWP}.market_hash_name`)).toBe(AWP);
  });
});
