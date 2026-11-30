import { afterEach, describe, expect, it, vi } from "vitest";
import { parseRetryAfter } from "../src/http.js";
import {
  Client,
  type ClientConfig,
  Cs2shError,
  RateLimitError,
  ServerError,
  TransportError,
} from "../src/index.js";
import { createMockFetch, error, json, spec } from "./support/mockFetch.js";

const OK = { response_time: "t", run_date: "2026-01-01", items: {} };

/** A client whose sleeper records every wait and returns at once. */
function recordingClient(extra: ClientConfig = {}) {
  const mock = createMockFetch();
  const sleeps: number[] = [];
  const client = new Client({
    apiKey: "cs2_test",
    fetch: mock.fetch,
    sleep: async (ms) => {
      sleeps.push(ms);
    },
    ...extra,
  });
  return { mock, client, sleeps };
}

function settle<T>(p: Promise<T>): Promise<T | unknown> {
  return p.then(
    (r) => r,
    (e) => e,
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
});

describe("retry policy: which failures retry", () => {
  it.each([408, 429, 500, 502, 503, 504])("retries HTTP %i", async (status) => {
    const { mock, client } = recordingClient({ maxRetries: 1 });
    mock.queue(error(status, { error: "x", message: "transient" }), json(OK));

    expect(await client.liquidity.items()).toEqual(OK);
    expect(mock.calls).toHaveLength(2);
  });

  it.each([400, 401, 403, 404, 405, 501, 505])("does not retry HTTP %i", async (status) => {
    const { mock, client, sleeps } = recordingClient({ maxRetries: 2 });
    mock.queue(error(status, { error: "x", message: "final" }), json(OK));

    const err = await settle(client.liquidity.items());

    expect(err).toBeInstanceOf(Cs2shError);
    expect((err as Cs2shError).status).toBe(status);
    expect(mock.calls).toHaveLength(1);
    expect(sleeps).toEqual([]);
  });

  it("retries a POST too (every endpoint is a read)", async () => {
    const { mock, client } = recordingClient({ maxRetries: 1 });
    mock.queue(error(503, { error: "service_unavailable", message: "busy" }), json(OK));

    await client.prices.latest({ items: ["x"] });

    expect(mock.calls.map((c) => c.method)).toEqual(["POST", "POST"]);
    expect(mock.calls[1].body).toEqual({ items: ["x"] });
  });

  it("stops after maxRetries and throws the last error", async () => {
    const { mock, client, sleeps } = recordingClient({ maxRetries: 3 });
    const busy = () => error(502, { error: "bad_gateway", message: "upstream" });
    mock.queue(busy(), busy(), busy(), busy(), json(OK));

    const err = await settle(client.liquidity.items());

    expect(err).toBeInstanceOf(ServerError);
    expect(mock.calls).toHaveLength(4);
    expect(sleeps).toHaveLength(3);
  });

  it("maxRetries 0 sends once", async () => {
    const { mock, client } = recordingClient({ maxRetries: 0 });
    mock.queue(spec({ throw: new TypeError("fetch failed") }), json(OK));

    expect(await settle(client.liquidity.items())).toBeInstanceOf(TransportError);
    expect(mock.calls).toHaveLength(1);
  });
});

describe("retry delays", () => {
  it("routes every retry wait through the injected sleeper", async () => {
    const { mock, client, sleeps } = recordingClient({ maxRetries: 2 });
    mock.queue(spec({ throw: new TypeError("fetch failed") }), error(500, {}), json(OK));

    await client.liquidity.items();

    expect(sleeps).toHaveLength(2);
  });

  it("uses full-jitter exponential backoff, base 500ms, capped at 8s", async () => {
    vi.spyOn(Math, "random").mockReturnValue(0.5);
    const { mock, client, sleeps } = recordingClient({ maxRetries: 6 });
    const busy = () => error(503, { error: "service_unavailable", message: "busy" });
    mock.queue(busy(), busy(), busy(), busy(), busy(), busy(), json(OK));

    await client.liquidity.items();

    // 0.5 * min(8000, 500 * 2^(n-1)) for retries n = 1..6.
    expect(sleeps).toEqual([250, 500, 1_000, 2_000, 4_000, 4_000]);
  });

  it("draws each backoff delay from [0, cap)", async () => {
    vi.spyOn(Math, "random").mockReturnValue(0);
    const { mock, client, sleeps } = recordingClient({ maxRetries: 1 });
    mock.queue(spec({ throw: new TypeError("fetch failed") }), json(OK));

    await client.liquidity.items();

    expect(sleeps).toEqual([0]);
  });

  it("waits a delta-seconds Retry-After exactly", async () => {
    const { mock, client, sleeps } = recordingClient({ maxRetries: 1 });
    mock.queue(error(429, { error: "rate_limited" }, { "Retry-After": "3" }), json(OK));

    await client.liquidity.items();

    expect(sleeps).toEqual([3_000]);
  });

  it("waits an HTTP-date Retry-After until that time", async () => {
    vi.useFakeTimers({ now: Date.parse("2026-11-30T12:00:00Z") });
    const { mock, client, sleeps } = recordingClient({ maxRetries: 1 });
    mock.queue(
      error(
        503,
        { error: "service_unavailable" },
        { "Retry-After": "Mon, 30 Nov 2026 12:00:07 GMT" },
      ),
      json(OK),
    );

    await client.liquidity.items();

    expect(sleeps).toEqual([7_000]);
  });

  it("falls back to backoff when Retry-After is unparseable", async () => {
    vi.spyOn(Math, "random").mockReturnValue(0.5);
    const { mock, client, sleeps } = recordingClient({ maxRetries: 1 });
    mock.queue(error(429, { error: "rate_limited" }, { "Retry-After": "soon" }), json(OK));

    await client.liquidity.items();

    expect(sleeps).toEqual([250]);
  });

  it("does not wait out a Retry-After above the default 60s cap", async () => {
    const { mock, client, sleeps } = recordingClient({ maxRetries: 2 });
    mock.queue(
      error(429, { error: "rate_limited", message: "slow down" }, { "Retry-After": "61" }),
      json(OK),
    );

    const err = await settle(client.liquidity.items());

    expect(err).toBeInstanceOf(RateLimitError);
    expect((err as RateLimitError).retryAfter).toBe(61);
    expect(mock.calls).toHaveLength(1);
    expect(sleeps).toEqual([]);
  });

  it("waits a Retry-After exactly at the cap", async () => {
    const { mock, client, sleeps } = recordingClient({ maxRetries: 1 });
    mock.queue(error(429, { error: "rate_limited" }, { "Retry-After": "60" }), json(OK));

    await client.liquidity.items();

    expect(sleeps).toEqual([60_000]);
  });

  it("honors a configured maxRetryAfterMs", async () => {
    const { mock, client, sleeps } = recordingClient({ maxRetries: 2, maxRetryAfterMs: 5_000 });
    mock.queue(
      error(503, { error: "service_unavailable" }, { "Retry-After": "5" }),
      error(503, { error: "service_unavailable" }, { "Retry-After": "6" }),
      json(OK),
    );

    const err = await settle(client.liquidity.items());

    expect(err).toBeInstanceOf(ServerError);
    expect((err as ServerError).retryAfter).toBe(6);
    expect(sleeps).toEqual([5_000]);
    expect(mock.calls).toHaveLength(2);
  });

  it("sets retryAfter on the error once retries are exhausted", async () => {
    const { mock, client } = recordingClient({ maxRetries: 0 });
    mock.queue(error(429, { error: "rate_limited" }, { "Retry-After": "2" }));

    const err = await settle(client.liquidity.items());

    expect((err as RateLimitError).retryAfter).toBe(2);
  });

  it("a caller abort during a retry wait rejects with the abort reason", async () => {
    const reason = new Error("stop");
    const ac = new AbortController();
    const mock = createMockFetch();
    mock.queue(error(503, {}), json(OK));
    const client = new Client({
      apiKey: "cs2_test",
      fetch: mock.fetch,
      maxRetries: 1,
      // A sleeper that ignores the signal: the transport re-checks after it.
      sleep: async () => {
        ac.abort(reason);
      },
    });

    expect(await settle(client.liquidity.items({ signal: ac.signal }))).toBe(reason);
    expect(mock.calls).toHaveLength(1);
  });
});

describe("parseRetryAfter", () => {
  const now = Date.parse("2026-11-30T12:00:00Z");

  it("reads delta-seconds and HTTP-dates", () => {
    expect(parseRetryAfter("0", now)).toBe(0);
    expect(parseRetryAfter(" 120 ", now)).toBe(120);
    expect(parseRetryAfter("Mon, 30 Nov 2026 12:01:00 GMT", now)).toBe(60);
    expect(parseRetryAfter("Mon, 30 Nov 2026 11:00:00 GMT", now)).toBe(0);
  });

  it("reads the obsolete RFC 850 and asctime date forms", () => {
    expect(parseRetryAfter("Monday, 30-Nov-26 12:00:30 GMT", now)).toBe(30);
    expect(parseRetryAfter("Mon Nov 30 12:00:45 2026", now)).toBe(45);
    expect(parseRetryAfter("Tue Dec  1 12:00:00 2026", now)).toBe(86_400);
  });

  it("rounds a date with a fractional remainder up to whole seconds", () => {
    expect(parseRetryAfter("Mon, 30 Nov 2026 12:00:05 GMT", now - 500)).toBe(6);
  });

  it("rejects anything else, decimals and non-HTTP date formats included", () => {
    expect(parseRetryAfter(null, now)).toBeUndefined();
    expect(parseRetryAfter("", now)).toBeUndefined();
    expect(parseRetryAfter("-1", now)).toBeUndefined();
    expect(parseRetryAfter("1.5", now)).toBeUndefined();
    expect(parseRetryAfter("later", now)).toBeUndefined();
    expect(parseRetryAfter("2026-11-30T12:00:05Z", now)).toBeUndefined();
    expect(parseRetryAfter("Mon, 30 Nov 2026 12:00:05 +0000", now)).toBeUndefined();
  });
});

describe("timeouts", () => {
  it("applies the client's timeoutMs to each attempt", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(spec({ hang: true }));
    const client = new Client({ apiKey: "k", fetch: mock.fetch, maxRetries: 0, timeoutMs: 5_000 });

    let outcome: unknown = "pending";
    client.liquidity.items().then(
      () => {
        outcome = "resolved";
      },
      (e) => {
        outcome = e;
      },
    );
    await vi.advanceTimersByTimeAsync(4_999);
    expect(outcome).toBe("pending");
    await vi.advanceTimersByTimeAsync(1);

    expect(outcome).toBeInstanceOf(TransportError);
    expect((outcome as TransportError).message).toBe("request timed out");
  });

  it("a per-call timeoutMs overrides the client's", async () => {
    vi.useFakeTimers();
    const mock = createMockFetch();
    mock.queue(spec({ hang: true }));
    const client = new Client({ apiKey: "k", fetch: mock.fetch, maxRetries: 0 });

    let outcome: unknown = "pending";
    client.liquidity.items({ timeoutMs: 1_000 }).then(
      () => {
        outcome = "resolved";
      },
      (e) => {
        outcome = e;
      },
    );
    await vi.advanceTimersByTimeAsync(999);
    expect(outcome).toBe("pending");
    await vi.advanceTimersByTimeAsync(1);

    expect(outcome).toBeInstanceOf(TransportError);
  });

  it("the per-call timeout applies to every attempt, and timeouts retry", async () => {
    vi.useFakeTimers();
    const { mock, client, sleeps } = recordingClient({ maxRetries: 1 });
    mock.queue(spec({ hang: true }), spec({ hang: true }));

    const settled = settle(client.liquidity.items({ timeoutMs: 1_000 }));
    await vi.advanceTimersByTimeAsync(2_000);

    expect(await settled).toBeInstanceOf(TransportError);
    expect(mock.calls).toHaveLength(2);
    expect(sleeps).toHaveLength(1);
  });

  it("rejects an invalid timeout", async () => {
    const mock = createMockFetch();
    expect(() => new Client({ fetch: mock.fetch, timeoutMs: 0 })).toThrow(RangeError);
    expect(() => new Client({ fetch: mock.fetch, timeoutMs: Number.POSITIVE_INFINITY })).toThrow(
      RangeError,
    );
    const client = new Client({ apiKey: "k", fetch: mock.fetch });
    await expect(client.liquidity.items({ timeoutMs: -1 })).rejects.toBeInstanceOf(RangeError);
    expect(mock.calls).toHaveLength(0);
  });

  it("rejects invalid retry settings", () => {
    const mock = createMockFetch();
    expect(() => new Client({ fetch: mock.fetch, maxRetries: -1 })).toThrow(RangeError);
    expect(() => new Client({ fetch: mock.fetch, maxRetries: 1.5 })).toThrow(RangeError);
    expect(() => new Client({ fetch: mock.fetch, maxRetryAfterMs: Number.NaN })).toThrow(
      RangeError,
    );
  });
});

describe("API key resolution", () => {
  it("falls back to CS2SH_API_KEY", async () => {
    vi.stubEnv("CS2SH_API_KEY", "cs2_from_env");
    const mock = createMockFetch();
    mock.queue(json(OK));

    await new Client({ fetch: mock.fetch }).liquidity.items();

    expect(mock.lastCall().headers.authorization).toBe("Bearer cs2_from_env");
  });

  it("an explicit empty key counts as unset and falls back to the environment (R2)", async () => {
    vi.stubEnv("CS2SH_API_KEY", "cs2_from_env");
    const mock = createMockFetch();
    mock.queue(json(OK));

    await new Client({ apiKey: "", fetch: mock.fetch }).liquidity.items();

    expect(mock.lastCall().headers.authorization).toBe("Bearer cs2_from_env");
  });

  it("an explicit key wins over the environment", async () => {
    vi.stubEnv("CS2SH_API_KEY", "cs2_from_env");
    const mock = createMockFetch();
    mock.queue(json(OK));

    await new Client({ apiKey: "cs2_explicit", fetch: mock.fetch }).liquidity.items();

    expect(mock.lastCall().headers.authorization).toBe("Bearer cs2_explicit");
  });
});
