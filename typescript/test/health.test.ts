import { describe, expect, it } from "vitest";
import { Client, type HealthResponse, SOURCES } from "../src/index.js";
import {
  expectNumberAt,
  expectSameAt,
  fixtureJson,
  jsonPath,
  objectAt,
} from "./support/fixtureJson.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch } from "./support/mockFetch.js";

const health = loadFixture<HealthResponse>("health");
const rawHealth = fixtureJson("health");

describe("client.health", () => {
  it("GETs /health and parses status/sources/stats", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/health", health);
    const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });

    const res = await client.health();

    expect(mock.lastCall().method).toBe("GET");
    expect(mock.lastCall().path).toBe("/health");

    expectSameAt(res.status, rawHealth, "status");
    expectSameAt(res.last_refreshed_at, rawHealth, "last_refreshed_at");

    // A deployment can report a subset of the supported price sources.
    expect(Object.keys(res.sources).sort()).toEqual(
      Object.keys(objectAt(rawHealth, "sources")).sort(),
    );
    expect(SOURCES).toEqual(expect.arrayContaining(Object.keys(res.sources)));
    expectSameAt(res.sources.buff.status, rawHealth, "sources.buff.status");
    expectSameAt(res.sources.buff.updated_at, rawHealth, "sources.buff.updated_at");

    expectNumberAt(res.stats.total_events, rawHealth, "stats.total_events");
    expectNumberAt(res.stats.market_hash_names, rawHealth, "stats.market_hash_names");
    expectNumberAt(res.stats.variant_items, rawHealth, "stats.variant_items");

    // /health has no currency.
    expect("currency" in res).toBe(false);
  });

  it("reports schema_ready and mirrors the optional variant/endpoint feeds", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/health", health);
    const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });

    const res = await client.health();

    // schema_ready says whether the runtime item catalog has loaded.
    expectSameAt(res.schema_ready, rawHealth, "schema_ready");
    expect(typeof res.schema_ready).toBe("boolean");

    // variants + endpoints stay optional in the model (older captures omit
    // them), so assert they mirror whatever the capture holds.
    expect(res.variants).toEqual(jsonPath(rawHealth, "variants"));
    expect(res.endpoints).toEqual(jsonPath(rawHealth, "endpoints"));
  });

  it("still omits Authorization when the client has a key", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/health", health);
    const client = new Client({ apiKey: "demo_throwaway", fetch: mock.fetch });

    await client.health();

    expect(mock.calls).toHaveLength(1);
    expect(mock.lastCall().headers.authorization).toBeUndefined();
    expect(mock.lastCall().headers["accept-encoding"]).toBe("gzip");
  });
});
