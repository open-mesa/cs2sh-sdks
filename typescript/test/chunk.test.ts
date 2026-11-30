import { describe, expect, it } from "vitest";
import { chunkItems, normalizeItems } from "../src/chunk.js";
import { Client } from "../src/index.js";
import { createMockFetch, json } from "./support/mockFetch.js";

describe("normalizeItems", () => {
  it("trims, drops empties, and dedupes preserving first-seen order", () => {
    expect(normalizeItems(["  a ", "b", "a", "", "   ", "c", "b", " a"])).toEqual(["a", "b", "c"]);
  });

  it("returns an empty array for an empty / all-blank input", () => {
    expect(normalizeItems([])).toEqual([]);
    expect(normalizeItems(["", "  ", "\t"])).toEqual([]);
  });
});

describe("chunkItems", () => {
  it("splits 250 items into 100 / 100 / 50", () => {
    const items = Array.from({ length: 250 }, (_, i) => `item-${i}`);
    const chunks = chunkItems(items);
    expect(chunks.map((c) => c.length)).toEqual([100, 100, 50]);
    // round-trips every (normalized) item exactly once
    expect(chunks.flat()).toEqual(items);
  });

  it("normalizes before splitting and honors a custom size", () => {
    expect(chunkItems(["a", "a", " a ", "b"])).toEqual([["a", "b"]]);
    expect(chunkItems(["a", "b", "c", "d", "e"], 2)).toEqual([["a", "b"], ["c", "d"], ["e"]]);
  });

  it("returns an empty list when there are no usable items", () => {
    expect(chunkItems([])).toEqual([]);
    expect(chunkItems(["", "  "])).toEqual([]);
  });
});

describe("postChunked merge", () => {
  it("omits errors entirely when no chunk reported any", async () => {
    const mock = createMockFetch();
    mock.queue(
      json({ response_time: "first", currency: "USD", items: { a: {} } }),
      json({ response_time: "second", currency: "USD", items: { b: {} } }),
    );
    const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });
    const items = Array.from({ length: 150 }, (_, i) => `item-${i}`);

    const merged = await client.prices.latest({ items });

    expect(Object.keys(merged.items)).toEqual(["a", "b"]);
    expect("errors" in merged).toBe(false);
    expect(merged.response_time).toBe("first");
  });
});
