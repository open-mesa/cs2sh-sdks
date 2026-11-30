import { describe, expect, it } from "vitest";
import { Client, type FXResponse } from "../src/index.js";
import { expectSameAt, fixtureJson } from "./support/fixtureJson.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch } from "./support/mockFetch.js";

const fx = loadFixture<FXResponse>("fx");
const rawFx = fixtureJson("fx");

describe("client.fx", () => {
  it("GETs /v1/fx with the bearer key and parses the rates", async () => {
    const mock = createMockFetch();
    mock.on("GET", "/v1/fx", fx);
    const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });

    const res = await client.fx();

    expect(mock.lastCall().url).toBe("https://api.cs2.sh/v1/fx");
    expect(mock.lastCall().headers.authorization).toBe("Bearer cs2_test");
    expectSameAt(res.base, rawFx, "base");
    expectSameAt(res.fresh, rawFx, "fresh");
    expectSameAt(res.updated_at, rawFx, "updated_at");
    expectSameAt(res.rates, rawFx, "rates");
    expect(res.rates[res.base]).toBe(1);
  });
});
