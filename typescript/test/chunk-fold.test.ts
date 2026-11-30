import { afterEach, describe, expect, it, vi } from "vitest";
import {
  Client,
  Cs2shError,
  type FetchLike,
  type LatestPricesResponse,
  PermissionDeniedError,
  UsageError,
  ValidationError,
} from "../src/index.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch, error, json, spec } from "./support/mockFetch.js";

const latest = loadFixture<LatestPricesResponse>("latest-prices");
const AWP = "AWP | Asiimov (Field-Tested)";

/** Default-config client (retries on; 400/403/404 are not retried anyway). */
function makeClient() {
  const mock = createMockFetch();
  const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });
  return { mock, client };
}

const items150 = Array.from({ length: 150 }, (_, i) => `item-${i}`);
const items250 = Array.from({ length: 250 }, (_, i) => `item-${i}`);

describe("S1 chunked POST never discards successfully-returned items", () => {
  it("(a) folds a chunk-2 all-invalid 400 (details.errors) instead of throwing", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      // chunk 1 (100 items) succeeds with real data
      json({
        response_time: "first",
        currency: "USD",
        items: { a: { market_hash_name: "a" } },
      }),
      // chunk 2 (50 items) is entirely invalid -> 400 carrying details.errors
      error(400, {
        error: "validation_error",
        message: "all requested items are invalid",
        details: {
          errors: [
            { item: "item-100", code: "invalid_format", message: "item name cannot be empty" },
            { item: "item-101", code: "unknown_item", message: "item not found in item mapping" },
          ],
        },
      }),
    );

    const res = await client.prices.latest({ items: items150 });

    // Two sequential POSTs, no throw.
    expect(mock.calls).toHaveLength(2);
    expect(mock.calls.every((c) => c.method === "POST")).toBe(true);
    // chunk-1 data preserved, chunk-2 problems folded into errors[].
    expect(Object.keys(res.items)).toEqual(["a"]);
    expect(res.errors).toEqual([
      { item: "item-100", code: "invalid_format", message: "item name cannot be empty" },
      { item: "item-101", code: "unknown_item", message: "item not found in item mapping" },
    ]);
    // first successful chunk supplies the envelope.
    expect(res.response_time).toBe("first");
    expect(res.currency).toBe("USD");
  });

  it("(b) folds a chunk-2 all-missing 404, synthesizing one error per chunk item", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      json({
        response_time: "first",
        currency: "USD",
        items: { a: { market_hash_name: "a" } },
      }),
      // all-missing 404 with NO details.errors -> SDK synthesizes per item.
      error(404, {
        error: "not_found",
        message: "no requested items found in latest cache; try /history",
      }),
    );

    const res = await client.prices.latest({ items: items150 });

    expect(mock.calls).toHaveLength(2);
    expect(Object.keys(res.items)).toEqual(["a"]);
    // one synthesized ItemError for each of chunk 2's 50 items.
    expect(res.errors).toHaveLength(50);
    expect(res.errors?.[0]).toEqual({
      item: "item-100",
      code: "not_in_cache",
      message: "no requested items found in latest cache; try /history",
    });
    expect(res.errors?.at(-1)?.item).toBe("item-149");
    expect(res.errors?.every((e) => e.code === "not_in_cache")).toBe(true);
  });

  it("(c) re-raises a non-foldable chunk error (403) even after a chunk succeeded", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      json({ response_time: "first", currency: "USD", items: { a: {} } }),
      error(403, {
        error: "forbidden",
        message:
          "Your plan only has access to latest endpoints. Upgrade to Scale for full API access.",
      }),
    );

    await expect(client.prices.latest({ items: items150 })).rejects.toBeInstanceOf(
      PermissionDeniedError,
    );
    expect(mock.calls).toHaveLength(2);
  });

  it("(d) a single all-invalid 400 (one chunk, <=100 items) still throws", async () => {
    const { mock, client } = makeClient();
    const items50 = Array.from({ length: 50 }, (_, i) => `x-${i}`);
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(400, {
        error: "validation_error",
        message: "all requested items are invalid",
        details: { errors: [{ item: "x-0", code: "invalid_format", message: "bad" }] },
      }),
    );

    await expect(client.prices.latest({ items: items50 })).rejects.toBeInstanceOf(ValidationError);
    expect(mock.calls).toHaveLength(1);
  });

  it("(e) merged errors[] preserves request order across mixed chunks", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      // chunk 1 (100): success WITH a partial error
      json({
        response_time: "first",
        currency: "USD",
        items: { a: { market_hash_name: "a" } },
        errors: [{ item: "e1", code: "unknown_item", message: "m1" }],
      }),
      // chunk 2 (100): all-missing 404 -> synthesized errors (items 100..199)
      error(404, {
        error: "not_found",
        message: "no requested items found in latest cache; try /history",
      }),
      // chunk 3 (50): success WITH a partial error
      json({
        response_time: "third",
        currency: "USD",
        items: { b: { market_hash_name: "b" } },
        errors: [{ item: "e3", code: "unknown_item", message: "m3" }],
      }),
    );

    const res = await client.prices.latest({ items: items250 });

    expect(mock.calls).toHaveLength(3);
    expect(Object.keys(res.items).sort()).toEqual(["a", "b"]);
    // chunk-1 error, then 100 synthesized chunk-2 errors, then chunk-3 error.
    expect(res.errors).toHaveLength(1 + 100 + 1);
    expect(res.errors?.[0]).toEqual({ item: "e1", code: "unknown_item", message: "m1" });
    expect(res.errors?.[1]).toEqual({
      item: "item-100",
      code: "not_in_cache",
      message: "no requested items found in latest cache; try /history",
    });
    expect(res.errors?.at(-1)).toEqual({ item: "e3", code: "unknown_item", message: "m3" });
    // envelope from the FIRST successful chunk.
    expect(res.response_time).toBe("first");
  });
});

describe("S3 partial results attach to a non-foldable mid-batch error", () => {
  const forbidden = error(403, {
    error: "forbidden",
    message: "Your plan only has access to latest endpoints. Upgrade to Scale for full API access.",
  });

  it("attaches the merged partial (items + envelope scalars) to the raised error", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      json({
        response_time: "first",
        currency: "USD",
        items: { a: { market_hash_name: "a" } },
      }),
      forbidden,
    );

    const err = await client.prices.latest({ items: items150 }).then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBeInstanceOf(PermissionDeniedError);
    const partial = (err as Cs2shError).partial as LatestPricesResponse;
    expect(partial).toBeDefined();
    expect(Object.keys(partial.items)).toEqual(["a"]);
    expect(partial.response_time).toBe("first");
    expect(partial.currency).toBe("USD");
  });

  it("attaches the partial to a transport failure too (network error after retries)", async () => {
    const mock = createMockFetch();
    mock.queue(
      json({ response_time: "first", currency: "USD", items: { a: { market_hash_name: "a" } } }),
      spec({ throw: new TypeError("fetch failed") }),
    );
    const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch, maxRetries: 0 });

    const err = await client.prices.latest({ items: items150 }).then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBeInstanceOf(Cs2shError);
    expect((err as Error).message).toBe("network request failed");
    const partial = (err as Cs2shError).partial as LatestPricesResponse;
    expect(Object.keys(partial?.items ?? {})).toEqual(["a"]);
  });

  it("folds earlier foldable-chunk errors into the partial's errors[]", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      json({
        response_time: "first",
        currency: "USD",
        items: { a: { market_hash_name: "a" } },
      }),
      // chunk 2: all-missing 404 -> folded (synthesized per item)
      error(404, {
        error: "not_found",
        message: "no requested items found in latest cache; try /history",
      }),
      // chunk 3: non-foldable -> raises, carrying chunks 1+2 as partial
      forbidden,
    );

    const err = await client.prices.latest({ items: items250 }).then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBeInstanceOf(PermissionDeniedError);
    const partial = (err as Cs2shError).partial as LatestPricesResponse;
    expect(Object.keys(partial.items)).toEqual(["a"]);
    expect(partial.errors).toHaveLength(100);
    expect(partial.errors?.[0]?.item).toBe("item-100");
  });

  it("leaves partial undefined when the failure precedes any success", async () => {
    const { mock, client } = makeClient();
    mock.queue(forbidden);

    const err = await client.prices.latest({ items: items150 }).then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBeInstanceOf(PermissionDeniedError);
    expect((err as Cs2shError).partial).toBeUndefined();
    expect(mock.calls).toHaveLength(1); // chunk 2 never sent
  });
});

describe("S4 chunks are sent one at a time", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  const body = (n: string) => ({ response_time: n, currency: "USD", items: { [n]: {} } });

  it("sends chunk 2 only after chunk 1 settles, even if a caller passes the removed chunkConcurrency", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(
      spec({ status: 200, body: body("first"), delayMs: 1_000 }),
      spec({ status: 200, body: body("second"), delayMs: 1_000 }),
      json(body("third")),
    );
    const config = { apiKey: "cs2_test", fetch: mock.fetch, chunkConcurrency: 3 };
    const client = new Client(config as ConstructorParameters<typeof Client>[0]);

    const settled = client.prices.latest({ items: items250 });
    await vi.advanceTimersByTimeAsync(999);
    expect(mock.calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(mock.calls).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(mock.calls).toHaveLength(3);

    const res = await settled;
    expect(Object.keys(res.items)).toEqual(["first", "second", "third"]);
    expect(res.response_time).toBe("first");
  });

  it("a caller abort stops the batch before the next chunk", async () => {
    const reason = new Error("caller aborted");
    const ac = new AbortController();
    const mock = createMockFetch();
    mock.queue(json(body("first")), json(body("second")));
    const fetchImpl: FetchLike = async (url, init) => {
      const res = await mock.fetch(url, init);
      ac.abort(reason);
      return res;
    };
    const client = new Client({ apiKey: "cs2_test", fetch: fetchImpl });

    const err = await client.prices.latest({ items: items150 }, { signal: ac.signal }).then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBe(reason);
    expect(mock.calls).toHaveLength(1);
  });
});

describe("S2 empty-item handling (filtered/POST calls)", () => {
  it("throws a UsageError for an all-whitespace items list, with no HTTP call", async () => {
    const { mock, client } = makeClient();

    await expect(client.prices.latest({ items: ["  ", "\t", ""] })).rejects.toBeInstanceOf(
      UsageError,
    );
    await expect(client.prices.latest({ items: [] })).rejects.toThrow(
      "items must hold at least one non-empty market_hash_name",
    );
    expect(mock.calls).toHaveLength(0);
  });

  it("archive.history with an all-blank items list throws UsageError without touching the network", async () => {
    const { mock, client } = makeClient();

    await expect(
      client.archive.history({ items: [" "], start: "2025-01-01" }),
    ).rejects.toBeInstanceOf(UsageError);
    expect(mock.calls).toHaveLength(0);
  });

  it("drops empty/blank names from a mixed list and POSTs only the real ones", async () => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/prices/latest", latest);

    await client.prices.latest({ items: [` ${AWP} `, "", "  ", AWP] });

    const call = mock.lastCall();
    expect(call.method).toBe("POST");
    expect(call.body).toEqual({ items: [AWP] });
  });

  it("reaches the GET dump only through latestAll; an empty items list throws", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/prices/latest", latest);

    await client.prices.latestAll();
    expect(mock.lastCall().method).toBe("GET");

    // provided-but-empty -> throw, never the ~100MB GET dump
    const callsBefore = mock.calls.length;
    await expect(client.prices.latest({ items: [] })).rejects.toBeInstanceOf(Cs2shError);
    await expect(client.archive.history({ items: [], start: "2025-01-01" })).rejects.toBeInstanceOf(
      Cs2shError,
    );
    expect(mock.calls.length).toBe(callsBefore); // no new HTTP calls
  });
});

describe("S5 two chunks returning the same item key", () => {
  // A request naming only a phase comes back keyed by the BASE name, with an
  // empty base series and only that phase under `variants`.
  const M9 = "★ M9 Bayonet | Doppler (Factory New)";
  const P1 = `${M9} | Phase 1`;
  const P2 = `${M9} | Phase 2`;
  const fillers = Array.from({ length: 99 }, (_, i) => `item-${i}`);
  const point = (bucket: string) => ({ bucket, buff: { close_ask: 1 } });
  const variant = (display: string, version: string, buckets: string[]) => ({
    market_hash_name: M9,
    name: `${M9} | ${display}`,
    display_name: display,
    version,
    count: buckets.length,
    data: buckets.map(point),
  });
  const history = (entry: object) => ({
    response_time: "t",
    currency: "USD",
    start: "s",
    end: "e",
    interval: "1d",
    items: { [M9]: entry },
  });
  /** What the server returns for the base name: full base series plus phases. */
  const baseEntry = (variants: Record<string, object>) => ({
    market_hash_name: M9,
    count: 2,
    data: [point("d1"), point("d2")],
    variants,
  });
  /** What the server returns for a lone phase name: empty base, that phase. */
  const phaseEntry = (display: string, version: string, buckets: string[]) => ({
    market_hash_name: M9,
    count: 0,
    data: [],
    variants: { [display]: variant(display, version, buckets) },
  });

  async function merged(items: string[], first: object, second: object) {
    const mock = createMockFetch();
    mock.queue(json(history(first)), json(history(second)));
    const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });
    const res = await client.prices.history({ items, start: "2026-11-01" });
    expect(mock.calls.map((c) => (c.body as { items: string[] }).items.length)).toEqual([100, 1]);
    return res.items[M9];
  }

  it("base then phase: keeps the base series and unions the phases", async () => {
    const entry = await merged(
      [M9, ...fillers, P2],
      baseEntry({ "Phase 1": variant("Phase 1", "p1", ["d1"]) }),
      phaseEntry("Phase 2", "p2", ["d2"]),
    );

    expect(entry.count).toBe(2);
    expect(entry.data.map((b) => b.bucket)).toEqual(["d1", "d2"]);
    expect(Object.keys(entry.variants ?? {})).toEqual(["Phase 1", "Phase 2"]);
    expect(entry.variants?.["Phase 2"].count).toBe(1);
  });

  it("phase then base: keeps the base series and the phase the base chunk lacked", async () => {
    const entry = await merged(
      [P2, ...fillers, M9],
      phaseEntry("Phase 2", "p2", ["d1"]),
      baseEntry({ "Phase 1": variant("Phase 1", "p1", ["d1"]) }),
    );

    expect(entry.count).toBe(2);
    expect(entry.data.map((b) => b.bucket)).toEqual(["d1", "d2"]);
    expect(Object.keys(entry.variants ?? {}).sort()).toEqual(["Phase 1", "Phase 2"]);
  });

  it("phase then base: the base chunk's fields replace the empty base; the earlier variant wins a collision (R10)", async () => {
    const entry = await merged(
      [P2, ...fillers, M9],
      phaseEntry("Phase 2", "p2", ["d1"]),
      baseEntry({
        "Phase 1": variant("Phase 1", "p1", ["d1"]),
        "Phase 2": variant("Phase 2", "p2", ["d1", "d2"]),
      }),
    );

    expect(entry.count).toBe(2);
    expect(entry.data).toHaveLength(2);
    expect(Object.keys(entry.variants ?? {})).toEqual(["Phase 2", "Phase 1"]);
    // Both chunks carried Phase 2; the earlier chunk's copy is kept.
    expect(entry.variants?.["Phase 2"].count).toBe(1);
  });

  it("base then phase: the earlier (base) chunk's variant wins a collision", async () => {
    const entry = await merged(
      [M9, ...fillers, P2],
      baseEntry({ "Phase 2": variant("Phase 2", "p2", ["d1", "d2"]) }),
      phaseEntry("Phase 2", "p2", ["d1"]),
    );

    expect(entry.count).toBe(2);
    expect(entry.variants?.["Phase 2"].count).toBe(2);
  });

  it("two phases, no base: unions both phases under the first-seen empty base", async () => {
    const entry = await merged(
      [P1, ...fillers, P2],
      phaseEntry("Phase 1", "p1", ["d1"]),
      phaseEntry("Phase 2", "p2", ["d2"]),
    );

    expect(entry.count).toBe(0);
    expect(entry.data).toEqual([]);
    expect(Object.keys(entry.variants ?? {})).toEqual(["Phase 1", "Phase 2"]);
  });
});
