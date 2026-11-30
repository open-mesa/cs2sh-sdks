import { describe, expect, it } from "vitest";
import { Client, type ItemLiquidityResponse } from "../src/index.js";
import { loadFixture } from "./support/loadFixture.js";
import { createMockFetch } from "./support/mockFetch.js";

const items = loadFixture<ItemLiquidityResponse>("liquidity-items");
const AWP = "AWP | Asiimov (Field-Tested)";
const USP = "USP-S | Printstream (Factory New)";
const M9 = "★ M9 Bayonet | Doppler (Factory New)";

function makeClient() {
  const mock = createMockFetch();
  const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });
  return { mock, client };
}

describe("liquidity.items", () => {
  it("GETs the absolute-bucket dataset with run_date and NO currency/errors", async () => {
    const { mock, client } = makeClient();
    mock.on("GET", "/v1/liquidity/items", items);

    const res = await client.liquidity.items();

    expect(mock.lastCall().method).toBe("GET");
    expect(mock.lastCall().path).toBe("/v1/liquidity/items");
    expect(res.run_date).toBe("2026-06-08");
    expect("currency" in res).toBe(false);
    expect("errors" in res).toBe(false);

    expect(res.items[AWP].liquidity).toBe("extremely_liquid");
    expect(res.items[AWP].estimated_sale_time).toBe("under 1 hour");
    expect(res.items[USP].liquidity).toBe("very_liquid");
    expect(res.items[USP].estimated_sale_time).toBe("2 - 6 hours");

    const blackPearl = res.items[M9].variants?.["Black Pearl"];
    expect(blackPearl?.liquidity).toBe("illiquid");
    expect(blackPearl?.estimated_sale_time).toBe("5 - 7 days");
    expect(blackPearl?.version).toBe("blackpearl");
  });
});
