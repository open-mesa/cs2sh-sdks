import { describe, expect, expectTypeOf, it } from "vitest";
import {
  Client,
  type LiveListingsResponse,
  type LiveOptionsResponse,
  type LiveRawResponse,
  type WithMeta,
  toRows,
} from "../src/index.js";
import { parseJson } from "../src/json.js";
import { fixtureJson } from "./support/fixtureJson.js";
import { createMockFetch, json } from "./support/mockFetch.js";

describe("parseJson keeps large integers at IR paths", () => {
  const big = "808836530722177024";

  it("quotes integers at the listed paths, through map keys and array indexes", () => {
    const text = `{"a":{"x":{"ids":{"c5game":${big},"buff":${big}}}},"list":[{"id":${big}}]}`;
    const parsed = parseJson(text, [
      ["a", "*", "ids", "c5game"],
      ["list", "*", "id"],
    ]) as { a: { x: { ids: { c5game: unknown; buff: unknown } } }; list: { id: unknown }[] };

    expect(parsed.a.x.ids.c5game).toBe(big);
    expect(parsed.list[0].id).toBe(big);
    // Not on a listed path: an ordinary (rounded) number.
    expect(typeof parsed.a.x.ids.buff).toBe("number");
  });

  it("matches a key written with escapes and leaves decimals and look-alike keys alone", () => {
    const text = `{"a\\u0062":{"n":${big},"m":1.5},"n":${big},"s":"{\\"n\\":1}"}`;
    const parsed = parseJson(text, [
      ["ab", "n"],
      ["ab", "m"],
    ]) as Record<string, Record<string, unknown> | unknown>;

    expect((parsed.ab as Record<string, unknown>).n).toBe(big);
    expect((parsed.ab as Record<string, unknown>).m).toBe(1.5);
    expect(typeof parsed.n).toBe("number");
    expect(parsed.s).toBe('{"n":1}');
  });

  it("throws on malformed input and parses plainly without paths", () => {
    expect(() => parseJson("{oops", [["a"]])).toThrow(SyntaxError);
    expect(parseJson('{"a":1}')).toEqual({ a: 1 });
  });
});

describe("pagination is lazy", () => {
  const page1 = fixtureJson("sales-csfloat-chain-page1");
  const page2 = fixtureJson("sales-csfloat-chain-page2");

  function setup() {
    const mock = createMockFetch();
    mock.queue(json(page1), json(page2));
    return { mock, client: new Client({ apiKey: "k", fetch: mock.fetch }) };
  }

  it("sends nothing until the iterator is consumed", async () => {
    const { mock, client } = setup();

    const pages = client.sales.csfloat.pages({ market_hash_name: "A" });
    const rows = client.sales.csfloat.iter({ market_hash_name: "A" });

    expect(mock.calls).toHaveLength(0);
    expect(pages[Symbol.asyncIterator]).toBeTypeOf("function");
    expect(rows[Symbol.asyncIterator]).toBeTypeOf("function");
  });

  it("stops requesting when the loop breaks", async () => {
    const { mock, client } = setup();

    for await (const page of client.sales.csfloat.pages({ market_hash_name: "A" })) {
      expect(page.meta.status).toBe(200);
      break;
    }

    expect(mock.calls).toHaveLength(1);
  });

  it("iter() crosses into the next page only when the rows run out", async () => {
    const { mock, client } = setup();
    const first = (page1.sales as unknown[]).length;
    const taken: unknown[] = [];

    for await (const sale of client.sales.csfloat.iter({ market_hash_name: "A" })) {
      taken.push(sale);
      if (taken.length === first + 1) break;
    }

    expect(mock.calls).toHaveLength(2);
    expect(mock.calls[1].body).toEqual({
      cursor: (page1.page as { next_cursor: string }).next_cursor,
    });
  });

  it("each page is tagged for toRows", async () => {
    const { client } = setup();
    for await (const page of client.sales.csfloat.pages({ market_hash_name: "A" })) {
      expect(toRows(page)).toHaveLength((page.sales ?? []).length);
    }
  });

  it("a caller abort stops the chain with the abort reason", async () => {
    const { mock, client } = setup();
    const controller = new AbortController();
    const reason = new Error("stop");
    const seen: number[] = [];

    const run = async () => {
      for await (const page of client.sales.csfloat.pages(
        { market_hash_name: "A" },
        { signal: controller.signal },
      )) {
        seen.push(page.sales.length);
        controller.abort(reason);
      }
    };

    await expect(run()).rejects.toBe(reason);
    expect(seen).toHaveLength(1);
    expect(mock.calls).toHaveLength(1);
  });
});

describe("generated method shapes", () => {
  it("raw live operations page but have no iter(); structured and options ones have both", () => {
    const client = new Client({ apiKey: "k", fetch: createMockFetch().fetch });

    expect(client.live.csfloat.listingsRaw.pages).toBeTypeOf("function");
    expect("iter" in client.live.csfloat.listingsRaw).toBe(false);
    expect(client.live.csfloat.listings.iter).toBeTypeOf("function");
    expect(client.live.csfloat.listingsOptions.iter).toBeTypeOf("function");
    // Steam buy orders do not paginate: a plain method.
    expect("pages" in client.live.steam.buyOrders).toBe(false);
  });

  it("types live.follow by path, and raw data as unknown", () => {
    const client = new Client({ apiKey: "k", fetch: createMockFetch().fetch });
    type Follow<P extends string> = ReturnType<typeof client.live.follow<P>>;

    expectTypeOf<Awaited<Follow<"/v1/live/csfloat/listings">>>().toEqualTypeOf<
      WithMeta<LiveListingsResponse>
    >();
    expectTypeOf<Awaited<Follow<"/v1/live/csfloat/listings/options">>>().toEqualTypeOf<
      WithMeta<LiveOptionsResponse>
    >();
    expectTypeOf<LiveRawResponse["data"]>().toEqualTypeOf<unknown>();
  });

  it("sends only declared query keys on a GET (R4)", async () => {
    const mock = createMockFetch();
    mock.queue(json({ response_time: "t", currency: "EUR", items: {} }));
    const client = new Client({ apiKey: "k", fetch: mock.fetch });

    await client.market.buff.latest({ currency: "EUR", extra: "x" } as { currency: "EUR" });

    expect(mock.lastCall().query).toBe("currency=EUR");
  });
});
