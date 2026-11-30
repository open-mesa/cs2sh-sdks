import { describe, expect, it } from "vitest";
import {
  Client,
  type Cs2shError,
  type LatestPricesResponse,
  PermissionDeniedError,
  type ResponseMeta,
  type WithMeta,
} from "../src/index.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch, error, json } from "./support/mockFetch.js";

const latest = loadFixture<LatestPricesResponse>("latest-prices");
const items150 = Array.from({ length: 150 }, (_, i) => `item-${i}`);
const items250 = Array.from({ length: 250 }, (_, i) => `item-${i}`);

function makeClient() {
  const mock = createMockFetch();
  const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch, maxRetries: 0 });
  return { mock, client };
}

const part = (id: string) =>
  json({ response_time: id, currency: "USD", items: { [id]: {} } }, 200, { "X-Request-ID": id });

describe("response meta", () => {
  it("exposes status, X-Request-ID, and rate limits on a GET response", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      json(latest, 200, {
        "X-Request-ID": "req-1",
        "X-RateLimit-Limit": "0.5",
        "X-RateLimit-Remaining": "0",
        "X-RateLimit-Reset": "97",
        "X-Live-Demo-Limit": "25",
        "X-Live-Demo-Remaining": "24",
      }),
    );

    const res = await client.prices.latestAll();

    expect(res.meta).toEqual<ResponseMeta>({
      status: 200,
      requestId: "req-1",
      rateLimit: { limit: 0.5, remaining: 0, reset: 97, demoLimit: 25, demoRemaining: 24 },
    });
  });

  it("is non-enumerable: absent from JSON, spread, keys, and equality", async () => {
    const { mock, client } = makeClient();
    mock.queue(json(latest, 200, { "X-Request-ID": "req-1" }));

    const res = await client.prices.latestAll();

    expect(res.meta.requestId).toBe("req-1");
    expect(JSON.stringify(res)).toBe(JSON.stringify(latest));
    expect(Object.keys(res)).toEqual(Object.keys(latest));
    expect("meta" in { ...res }).toBe(false);
    expect(Object.getOwnPropertyDescriptor(res, "meta")?.enumerable).toBe(false);
    expect(res).toEqual(latest);
  });

  it("omits requestId and rateLimit when the headers are absent", async () => {
    const { mock, client } = makeClient();
    mock.queue(json({ status: "up" }));

    const res = await client.health();

    expect(res.meta).toEqual({ status: 200 });
    expect(res.meta.rateLimit).toBeUndefined();
  });

  it("reports only the rate-limit headers that are present", async () => {
    const { mock, client } = makeClient();
    mock.queue(json({ base: "USD", rates: {} }, 200, { "X-RateLimit-Remaining": "7" }));

    const res = await client.fx();

    expect(res.meta.rateLimit).toEqual({ remaining: 7 });
  });

  it("reads a fractional X-RateLimit-Limit and drops a malformed integer header (R15)", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      json({ base: "USD", rates: {} }, 200, {
        "X-RateLimit-Limit": "0.5",
        "X-RateLimit-Remaining": "1.5",
        "X-RateLimit-Reset": "soon",
        "X-Live-Demo-Limit": "100",
        "X-Live-Demo-Remaining": "-1",
      }),
    );

    const res = await client.fx();

    expect(res.meta.rateLimit).toEqual({ limit: 0.5, demoLimit: 100 });
  });

  it("is on a single-chunk POST response", async () => {
    const { mock, client } = makeClient();
    mock.queue(part("only"));

    const res = await client.prices.latest({ items: ["x"] });

    expect(res.meta).toEqual({ status: 200, requestId: "only" });
  });

  it("a merged chunked response carries the last chunk's meta", async () => {
    const { mock, client } = makeClient();
    mock.queue(part("c1"), part("c2"), part("c3"));

    const res = await client.prices.latest({ items: items250 });

    expect(Object.keys(res.items)).toEqual(["c1", "c2", "c3"]);
    expect(res.response_time).toBe("c1");
    expect(res.meta).toEqual({ status: 200, requestId: "c3" });
    expect(Object.getOwnPropertyDescriptor(res, "meta")?.enumerable).toBe(false);
  });

  it("a folded last chunk leaves the last successful chunk's meta", async () => {
    const { mock, client } = makeClient();
    mock.queue(
      part("c1"),
      part("c2"),
      error(
        404,
        { error: "not_found", message: "no requested items found in latest cache" },
        { "X-Request-ID": "c3" },
      ),
    );

    const res = await client.prices.latest({ items: items250 });

    expect(res.errors).toHaveLength(50);
    expect(res.meta.requestId).toBe("c2");
  });

  it("a partial attached to a mid-batch error carries meta too", async () => {
    const { mock, client } = makeClient();
    mock.queue(part("c1"), error(403, { error: "forbidden", message: "no plan" }));

    const err = await client.prices.latest({ items: items150 }).then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBeInstanceOf(PermissionDeniedError);
    const partial = (err as Cs2shError).partial as WithMeta<LatestPricesResponse>;
    expect(partial.meta.requestId).toBe("c1");
    expect("meta" in JSON.parse(JSON.stringify(partial))).toBe(false);
  });
});
