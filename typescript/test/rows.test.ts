import { describe, expect, it } from "vitest";
import { ROWS } from "../src/generated/spec.js";
import {
  Client,
  type HistoryResponse,
  type LatestPricesResponse,
  UsageError,
  toRows,
} from "../src/index.js";
import { compareCodePoints } from "../src/rows.js";
import { fixtureJson } from "./support/fixtureJson.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch, json } from "./support/mockFetch.js";

const AWP = "AWP | Asiimov (Field-Tested)";

function client(...bodies: unknown[]) {
  const mock = createMockFetch();
  mock.queue(...bodies.map((body) => json(body)));
  return new Client({ apiKey: "k", fetch: mock.fetch });
}

function columnsOf(type: string): string[] {
  return ROWS[type].columns.map((column) => column.name);
}

describe("compareCodePoints", () => {
  it("orders by code point where UTF-16 units disagree", () => {
    // U+FF5E is one unit (0xFF5E); U+1F600 is the pair 0xD83D 0xDE00. UTF-16
    // unit order puts the pair first, code point order puts it last.
    const keys = ["\u{1F600}", "～", "a", "ab", ""];
    expect([...keys].sort()).toEqual(["", "a", "ab", "\u{1F600}", "～"]);
    expect([...keys].sort(compareCodePoints)).toEqual(["", "a", "ab", "～", "\u{1F600}"]);
  });
});

describe("toRows on a client response", () => {
  it("gives every column of the table, in order, on every row", async () => {
    const raw = fixtureJson("latest-prices");
    const rows = toRows(await client(raw).prices.latest({ items: [AWP] }));

    expect(rows.length).toBeGreaterThan(1);
    for (const row of rows) {
      expect(Object.keys(row)).toEqual(columnsOf("LatestPricesResponse"));
    }
    expect(rows[0].currency).toBe(raw.currency);
  });

  it("sorts items and variants by code point, each base entry before its variants", () => {
    const entry = (name: string, variants?: string[]) => ({
      market_hash_name: name,
      buff: { ask: 1 },
      ...(variants && {
        variants: Object.fromEntries(variants.map((v) => [v, { name: `${name} | ${v}` }])),
      }),
    });
    const response = {
      response_time: "t",
      currency: "USD",
      items: {
        "\u{1F600} b": entry("\u{1F600} b"),
        "～ a": entry("～ a", ["Phase 2", "Emerald", "\u{1F600}", "～"]),
      },
    };
    const rows = toRows(response, "LatestPricesResponse");

    expect(rows.map((row) => [row.market_hash_name, row.variant])).toEqual([
      ["～ a", ""],
      ["～ a", "Emerald"],
      ["～ a", "Phase 2"],
      ["～ a", "～"],
      ["～ a", "\u{1F600}"],
      ["\u{1F600} b", ""],
    ]);
    expect(rows[1].name).toBe("～ a | Emerald");
    expect(rows[0].name).toBeNull();
  });

  it("keeps the type tag on a merged chunked response", async () => {
    const page = (name: string) => ({
      response_time: "t",
      currency: "EUR",
      items: { [name]: { market_hash_name: name, buff: { ask: 1 } } },
    });
    const items = Array.from({ length: 101 }, (_, i) => `Item ${i}`);
    const res = await client(page("Item 0"), page("Item 100")).prices.latest({ items });

    expect(toRows(res).map((row) => [row.market_hash_name, row.currency, row.buff_ask])).toEqual([
      ["Item 0", "EUR", 1],
      ["Item 100", "EUR", 1],
    ]);
  });
});

describe("toRows levels (R30)", () => {
  const youpin = (intervals: unknown) => ({
    start: "s",
    end: "e",
    currency: "USD",
    items: { A: { market_hash_name: "A", intervals } },
  });

  it("gives an entry with an empty first-level collection no rows", () => {
    const empty = { currency: "USD", items: { A: { market_hash_name: "A", data: [] } } };
    expect(toRows(empty, "HistoryResponse")).toEqual([]);
    expect(toRows(youpin({}), "ArchiveYoupinResponse")).toEqual([]);
    expect(toRows(youpin(null), "ArchiveYoupinResponse")).toEqual([]);
  });

  it("walks a fields level in IR key order, skipping null, padding an empty deeper level", () => {
    const rows = toRows(
      youpin({
        "12h": { count: 0, data: [] },
        "1h": { count: 2, data: [{ bucket: "b1", price: 1.5 }, { bucket: "b2" }] },
        "4h": null,
      }),
      "ArchiveYoupinResponse",
    );

    expect(rows.map((row) => [row.interval, row.count, row.bucket, row.price])).toEqual([
      ["1h", 2, "b1", 1.5],
      ["1h", 2, "b2", null],
      ["12h", 0, null, null],
    ]);
  });

  it("puts each outer level's fields on every inner row", () => {
    const response = {
      currency: "USD",
      items: {
        A: {
          market_hash_name: "A",
          count: 1,
          data: [
            {
              bucket: "b",
              top_generic_bid: 142,
              orders: [
                { price: 150, quantity: 1, kind: "mixed", conditions: { min_float: 0.15 } },
                { price: 151, quantity: 2, kind: "generic" },
              ],
            },
          ],
        },
      },
    };
    const rows = toRows(response, "CSFloatBuyOrdersHistoryResponse");

    expect(
      rows.map((row) => [row.count, row.top_generic_bid, row.price, row.conditions_min_float]),
    ).toEqual([
      [1, 142, 150, 0.15],
      [1, 142, 151, null],
    ]);
  });

  it("reads a value that is not a scalar as null, and never adds unknown fields", () => {
    const response = {
      currency: "USD",
      items: { A: { market_hash_name: "A", buff: { ask: { nested: 1 }, surprise: 2 } } },
    };
    const [row] = toRows(response, "LatestPricesResponse");

    expect(row.buff_ask).toBeNull();
    expect(Object.keys(row)).toEqual(columnsOf("LatestPricesResponse"));
  });
});

describe("toRows on sales pages (root response)", () => {
  it("gives one row per sale with the page's market_hash_name and currency", async () => {
    const raw = fixtureJson("sales-csfloat");
    const rows = toRows(await client(raw).sales.csfloat({ market_hash_name: "x" }));

    expect(rows).toHaveLength((raw.sales as unknown[]).length);
    expect(Object.keys(rows[0]).slice(0, 4)).toEqual([
      "market_hash_name",
      "currency",
      "sale_id",
      "time",
    ]);
    expect(rows[0].market_hash_name).toBe(raw.market_hash_name);
    expect(rows[0].sale_id).toBe((raw.sales as { sale_id: string }[])[0].sale_id);
  });
});

describe("toRows type resolution (R29)", () => {
  it("flattens a plain parsed object when given its IR type name", () => {
    const latest = loadFixture<LatestPricesResponse>("latest-prices");
    expect(toRows(latest, "LatestPricesResponse").length).toBeGreaterThan(0);
  });

  it("rejects an untyped object and every type without a rows table", async () => {
    const history = loadFixture<HistoryResponse>("history-1d");
    expect(() => toRows(history)).toThrow(UsageError);
    expect(() => toRows(history, "FXResponse")).toThrow(UsageError);
    expect(() => toRows(history, "toString")).toThrow(UsageError);
    const fx = await client(fixtureJson("fx")).fx();
    expect(() => toRows(fx)).toThrow(UsageError);
  });
});
