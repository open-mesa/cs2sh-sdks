import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  Client,
  Cs2shError,
  type FetchLike,
  type HealthResponse,
  type LatestPricesResponse,
  RateLimitError,
  TransportError,
  UsageError,
  ValidationError,
} from "../src/index.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch, error, json, spec } from "./support/mockFetch.js";

const latest = loadFixture<LatestPricesResponse>("latest-prices");
const API_KEY = "cs2_test_key";

function clientWith(fetch: ReturnType<typeof createMockFetch>["fetch"], extra = {}) {
  return new Client({ apiKey: API_KEY, fetch, ...extra });
}

describe("Client construction", () => {
  it("constructs without an apiKey (keyless client)", () => {
    vi.stubEnv("CS2SH_API_KEY", "");
    const mock = createMockFetch();
    expect(() => new Client({ fetch: mock.fetch })).not.toThrow();
    expect(() => new Client({ apiKey: "", fetch: mock.fetch })).not.toThrow();
    vi.unstubAllEnvs();
  });

  it("exposes the resource surface", () => {
    const mock = createMockFetch();
    const client = clientWith(mock.fetch);
    expect(client.prices).toBeDefined();
    expect(client.liquidity).toBeDefined();
    expect(client.archive).toBeDefined();
    expect(client.market.buff).toBeDefined();
    expect(client.market.steam).toBeDefined();
    expect(typeof client.health).toBe("function");
  });
});

describe("transport: URL + defaults", () => {
  it("defaults baseUrl to https://api.cs2.sh and uses the injected fetch", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/v1/prices/latest", latest);
    const client = clientWith(mock.fetch);

    const res = await client.prices.latestAll();

    expect(res.currency).toBe("USD");
    expect(mock.calls).toHaveLength(1);
    expect(mock.lastCall().url).toBe("https://api.cs2.sh/v1/prices/latest");
  });

  it("trims a trailing slash from baseUrl", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/v1/prices/latest", latest);
    const client = clientWith(mock.fetch, { baseUrl: "https://example.test/" });

    await client.prices.latestAll();

    expect(mock.lastCall().url).toBe("https://example.test/v1/prices/latest");
  });

  it("appends no query string when no query parameter is set", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/v1/prices/latest", latest);
    const client = clientWith(mock.fetch);

    await client.prices.latestAll();
    await client.prices.latestAll({ sources: [] });

    for (const call of mock.calls) {
      expect(call.url).toBe("https://api.cs2.sh/v1/prices/latest");
    }
  });

  it("encodes GET query parameters with sorted keys and one comma-joined sources key", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/v1/prices/latest", latest);
    const client = clientWith(mock.fetch);

    await client.prices.latestAll({ sources: ["steam", "buff"], currency: "EUR" });

    const call = mock.lastCall();
    expect(call.path).toBe("/v1/prices/latest");
    expect(call.query).toBe("currency=EUR&sources=steam%2Cbuff");
    expect(new URL(call.url).searchParams.getAll("sources")).toEqual(["steam,buff"]);
  });

  it("never puts a query string on a POST", async () => {
    const mock = createMockFetch();
    mock.on("POST", "/v1/prices/latest", latest);
    const client = clientWith(mock.fetch);

    await client.prices.latest({ items: ["x"], sources: ["buff"], currency: "EUR" });

    expect(mock.lastCall().query).toBe("");
    expect(mock.lastCall().body).toEqual({ items: ["x"], sources: ["buff"], currency: "EUR" });
  });
});

describe("transport: headers", () => {
  it("sends Authorization + Accept-Encoding: gzip on a GET (no Content-Type)", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/v1/prices/latest", latest);
    const client = clientWith(mock.fetch);

    await client.prices.latestAll();

    const { headers, method, rawBody } = mock.lastCall();
    expect(method).toBe("GET");
    expect(headers.authorization).toBe(`Bearer ${API_KEY}`);
    expect(headers["accept-encoding"]).toBe("gzip");
    expect(headers["content-type"]).toBeUndefined();
    expect(rawBody).toBeUndefined();
  });

  it("sends Content-Type: application/json + a JSON body on a POST", async () => {
    const mock = createMockFetch();
    mock.on("POST", "/v1/prices/latest", latest);
    const client = clientWith(mock.fetch);

    await client.prices.latest({ items: ["AWP | Asiimov (Field-Tested)"] });

    const call = mock.lastCall();
    expect(call.method).toBe("POST");
    expect(call.headers.authorization).toBe(`Bearer ${API_KEY}`);
    expect(call.headers["accept-encoding"]).toBe("gzip");
    expect(call.headers["content-type"]).toBe("application/json");
    expect(call.rawBody).toBe(JSON.stringify({ items: ["AWP | Asiimov (Field-Tested)"] }));
    expect(call.body).toEqual({ items: ["AWP | Asiimov (Field-Tested)"] });
  });
});

describe("keyless client (auth gating)", () => {
  const health = loadFixture<HealthResponse>("health");

  // A key in the environment would otherwise make these clients keyed.
  beforeEach(() => {
    vi.stubEnv("CS2SH_API_KEY", "");
  });
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("health() works with no key and sends NO Authorization header", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/health", health);
    const client = new Client({ fetch: mock.fetch });

    const res = await client.health();

    expect(res.status).toBe("up");
    expect(mock.calls).toHaveLength(1);
    expect(mock.lastCall().headers.authorization).toBeUndefined();
    expect(mock.lastCall().headers["accept-encoding"]).toBe("gzip");
  });

  it("an authenticated method rejects with UsageError before any fetch", async () => {
    const mock = createMockFetch();
    const client = new Client({ fetch: mock.fetch });

    await expect(client.prices.latestAll()).rejects.toBeInstanceOf(UsageError);
    await expect(client.prices.latest({ items: ["x"] })).rejects.toThrow(
      "an API key is required for POST /v1/prices/latest: pass apiKey or set CS2SH_API_KEY",
    );
    await expect(client.schema()).rejects.toBeInstanceOf(UsageError);
    await expect(client.account()).rejects.toBeInstanceOf(UsageError);
    expect(mock.calls).toHaveLength(0);
  });
});

describe("transport: retry + backoff", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("retries a 429 then succeeds within maxRetries", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(error(429, { error: "rate_limited", message: "rate limited" }), json(latest));
    const client = clientWith(mock.fetch, { maxRetries: 2 });

    const settled = client.prices.latestAll().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(30_000);
    await vi.advanceTimersByTimeAsync(0);
    const res = await settled;

    expect(res).not.toBeInstanceOf(Error);
    expect((res as LatestPricesResponse).currency).toBe("USD");
    expect(mock.calls).toHaveLength(2);
  });

  it("retries 5xx responses", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(error(500, { error: "internal_error", message: "boom" }), json(latest));
    const client = clientWith(mock.fetch, { maxRetries: 2 });

    const settled = client.prices.latestAll().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(30_000);
    const res = await settled;

    expect(res).not.toBeInstanceOf(Error);
    expect(mock.calls).toHaveLength(2);
  });

  it("uses a default of >=2 retries (429, 429, 200 → success)", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(
      error(429, { error: "rate_limited", message: "rate limited" }),
      error(429, { error: "rate_limited", message: "rate limited" }),
      json(latest),
    );
    const client = clientWith(mock.fetch); // no maxRetries override

    const settled = client.prices.latestAll().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(60_000);
    const res = await settled;

    expect(res).not.toBeInstanceOf(Error);
    expect(mock.calls).toHaveLength(3);
  });

  it("defaults to 2 retries (3 total sends)", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    const limited = () => error(429, { error: "rate_limited", message: "rate limited" });
    mock.queue(limited(), limited(), limited(), json(latest));
    const client = clientWith(mock.fetch);

    const settled = client.prices.latestAll().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(60_000);
    const res = await settled;

    expect(res).toBeInstanceOf(RateLimitError);
    expect(mock.calls).toHaveLength(3);
  });

  it("throws RateLimitError after exhausting retries", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(
      error(429, { error: "rate_limited", message: "rate limited" }),
      error(429, { error: "rate_limited", message: "rate limited" }),
      error(429, { error: "rate_limited", message: "rate limited" }),
    );
    const client = clientWith(mock.fetch, { maxRetries: 2 });

    const settled = client.prices.latestAll().then(
      () => "resolved",
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(60_000);
    const res = await settled;

    expect(res).toBeInstanceOf(RateLimitError);
    expect(mock.calls).toHaveLength(3);
  });

  it("cancels the unread body of a response it is about to retry", async () => {
    vi.useFakeTimers();
    let cancelled = false;
    const retryable = new Response(
      new ReadableStream({
        cancel() {
          cancelled = true;
        },
      }),
      { status: 503 },
    );
    const responses = [retryable, new Response(JSON.stringify(latest), { status: 200 })];
    const fetchImpl: FetchLike = () => Promise.resolve(responses.shift() as Response);
    const client = clientWith(fetchImpl, { maxRetries: 1 });

    const settled = client.prices.latestAll().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(30_000);

    expect(await settled).toEqual(latest);
    expect(cancelled).toBe(true);
  });

  it("does NOT retry a 400", async () => {
    const mock = createMockFetch();
    mock.queue(error(400, { error: "validation_error", message: "bad" }));
    const client = clientWith(mock.fetch, { maxRetries: 2 });

    await expect(client.prices.latest({ items: ["x"] })).rejects.toBeInstanceOf(ValidationError);
    expect(mock.calls).toHaveLength(1);
  });

  it("waits the server's Retry-After instead of the jittered backoff", async () => {
    vi.useFakeTimers();
    vi.spyOn(Math, "random").mockReturnValue(0);
    const mock = createMockFetch();
    mock.queue(
      error(429, { error: "rate_limited", message: "rate limited" }, { "Retry-After": "45" }),
      json(latest),
    );
    const client = clientWith(mock.fetch, { maxRetries: 1 });

    const settled = client.prices.latestAll().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(44_999);
    expect(mock.calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(mock.calls).toHaveLength(2);

    const res = await settled;
    expect((res as LatestPricesResponse).currency).toBe("USD");
  });
});

describe("transport: timeout + abort", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("aborts a hung physical request after the default 30s timeout", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(spec({ hang: true }));
    const client = clientWith(mock.fetch, { maxRetries: 0 });

    let settledWith: unknown = "pending";
    client.prices.latestAll().then(
      () => {
        settledWith = "resolved";
      },
      (e) => {
        settledWith = e;
      },
    );
    await vi.advanceTimersByTimeAsync(29_999);
    expect(settledWith).toBe("pending");
    await vi.advanceTimersByTimeAsync(1);

    expect(settledWith).toBeInstanceOf(TransportError);
    expect(mock.calls).toHaveLength(1);
  });

  it("rejects immediately for a caller-aborted signal without retrying", async () => {
    const mock = createMockFetch();
    mock.queue(spec({ hang: true }));
    const client = clientWith(mock.fetch, { maxRetries: 2 });
    const ac = new AbortController();
    ac.abort();

    const res = await client.prices.latestAll(undefined, { signal: ac.signal }).then(
      () => "resolved",
      (e) => e,
    );

    expect(res).toBeInstanceOf(Error);
    expect(mock.calls.length).toBeLessThanOrEqual(1);
  });

  it("applies the timeout to the success body download", async () => {
    vi.useFakeTimers();
    let aborts = 0;
    const fetchImpl: FetchLike = (_url, init) => {
      const signal = init.signal;
      signal?.addEventListener("abort", () => {
        aborts += 1;
      });
      const res = {
        ok: true,
        status: 200,
        headers: new Headers(),
        text: () =>
          new Promise((resolve, reject) => {
            signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
            setTimeout(() => resolve(JSON.stringify(latest)), 60_000);
          }),
      } as unknown as Response;
      return Promise.resolve(res);
    };
    const client = new Client({ apiKey: API_KEY, fetch: fetchImpl, maxRetries: 0 });

    const settled = client.prices.latestAll().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(30_000);
    const res = await settled;

    expect(res).toBeInstanceOf(Error);
    expect(aborts).toBe(1);
  });

  it("the caller signal still aborts a pending success-body read", async () => {
    const ac = new AbortController();
    // Headers arrive instantly; the body read settles only when the linked
    // request signal aborts.
    const fetchImpl: FetchLike = (_url, init) => {
      const signal = init.signal;
      const res = {
        ok: true,
        status: 200,
        headers: new Headers(),
        text: () =>
          new Promise((_resolve, reject) => {
            if (signal?.aborted) {
              reject(signal.reason);
              return;
            }
            signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
          }),
      } as unknown as Response;
      return Promise.resolve(res);
    };
    const client = new Client({ apiKey: API_KEY, fetch: fetchImpl, maxRetries: 0 });

    const settled = client.prices.latestAll(undefined, { signal: ac.signal }).then(
      () => "resolved",
      (e) => e,
    );
    ac.abort(new Error("caller aborted"));
    const res = await settled;

    expect(res).toBeInstanceOf(Error);
  });
});

describe("transport: failure classification", () => {
  const liquidity = { response_time: "t", run_date: "2026-01-01", items: {} };

  afterEach(() => {
    vi.useRealTimers();
  });

  it("retries a network error, then succeeds", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(spec({ throw: new TypeError("fetch failed") }), json(liquidity));
    const client = clientWith(mock.fetch, { maxRetries: 1 });

    const settled = client.liquidity.items().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(30_000);

    expect(await settled).toEqual(liquidity);
    expect(mock.calls).toHaveLength(2);
  });

  it("wraps a network error that outlasts the retries, keeping the cause", async () => {
    const cause = new TypeError("fetch failed");
    const mock = createMockFetch();
    mock.queue(spec({ throw: cause }));
    const client = clientWith(mock.fetch, { maxRetries: 0 });

    const err = await client.liquidity.items().then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBeInstanceOf(TransportError);
    expect((err as TransportError).message).toBe("network request failed");
    expect((err as TransportError).cause).toBe(cause);
  });

  it("retries an attempt that timed out", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(spec({ hang: true }), json(liquidity));
    const client = clientWith(mock.fetch, { maxRetries: 1 });

    const settled = client.liquidity.items().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(30_000);
    await vi.advanceTimersByTimeAsync(1_000);

    expect(await settled).toEqual(liquidity);
    expect(mock.calls).toHaveLength(2);
  });

  it("reports a timeout that outlasts the retries as a timeout", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(spec({ hang: true }));
    const client = clientWith(mock.fetch, { maxRetries: 0 });

    const settled = client.liquidity.items().then(
      () => "resolved",
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(30_000);

    expect(((await settled) as Error).message).toBe("request timed out");
  });

  it("does not retry an unparseable 200 body", async () => {
    const mock = createMockFetch();
    mock.queue(spec({ status: 200, rawBody: "{not json" }), json(liquidity));
    const client = clientWith(mock.fetch, { maxRetries: 2 });

    const err = await client.liquidity.items().then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBeInstanceOf(TransportError);
    expect((err as Error).message).toBe("response body is not JSON");
    expect(mock.calls).toHaveLength(1);
  });

  it("surfaces the caller's abort reason when it aborts mid-request", async () => {
    const reason = new Error("caller aborted");
    const mock = createMockFetch();
    mock.queue(spec({ hang: true }));
    const client = clientWith(mock.fetch, { maxRetries: 2 });
    const ac = new AbortController();

    const settled = client.liquidity.items({ signal: ac.signal }).then(
      () => "resolved",
      (e) => e,
    );
    await Promise.resolve();
    ac.abort(reason);

    expect(await settled).toBe(reason);
    expect(mock.calls).toHaveLength(1);
  });
});

describe("transport: request pacing (requestsPerSecond)", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("spaces chunked sends at the min interval (10 rps → 100ms apart)", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    const items = Array.from({ length: 250 }, (_, i) => `item-${i}`);
    const part = (n: string) => json({ response_time: n, currency: "USD", items: {} });
    mock.queue(part("first"), part("second"), part("third"));
    const client = clientWith(mock.fetch, { requestsPerSecond: 10 });

    const settled = client.prices.latest({ items: items }).then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(0);
    expect(mock.calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(99);
    expect(mock.calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(mock.calls).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(100);
    expect(mock.calls).toHaveLength(3);

    const res = await settled;
    expect(res).not.toBeInstanceOf(Error);
  });

  it("paces retries too (physical sends, not logical calls)", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(
      error(429, { error: "rate_limited", message: "rate limited" }, { "Retry-After": "0" }),
      json(latest),
    );
    const client = clientWith(mock.fetch, { requestsPerSecond: 10, maxRetries: 1 });

    const settled = client.prices.latestAll().then(
      (r) => r,
      (e) => e,
    );
    await vi.advanceTimersByTimeAsync(99);
    expect(mock.calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(mock.calls).toHaveLength(2);

    const res = await settled;
    expect((res as LatestPricesResponse).currency).toBe("USD");
  });
});
