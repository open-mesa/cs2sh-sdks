import { describe, expect, it } from "vitest";
import { Client } from "../src/index.js";
import {
  arrayAt,
  expectAbsentAt,
  expectNumberAt,
  expectSameAt,
  fixtureJson,
  jsonPath,
  objectAt,
} from "./support/fixtureJson.js";
import { loadFixtureRaw } from "./support/loadFixture.js";
import { createMockFetch, spec } from "./support/mockFetch.js";

const schemaRaw = loadFixtureRaw("schema");
const rawSchema = fixtureJson("schema");

const AK = "AK-47 | Redline (Field-Tested)";
const DOPPLER = "★ Karambit | Doppler (Factory New)";
const DOPPLER_P2 = "★ Karambit | Doppler (Factory New) | Phase 2";
const CASE_HARDENED = "★ Karambit | Case Hardened (Field-Tested)";
const STICKER = "Sticker | 00 Nation (Glitter) | Rio 2022";
const CONTAINER = "Huntsman Weapon Case";

function makeClient(apiKey = "cs2_test") {
  const mock = createMockFetch();
  mock.on("GET", "/v1/schema", spec({ status: 200, rawBody: schemaRaw }));
  const client = new Client({ apiKey, fetch: mock.fetch });
  return { mock, client };
}

/**
 * Assert a c5game id survived as the EXACT digit string in the raw payload.
 * `JSON.parse` would round ids past `Number.MAX_SAFE_INTEGER`, so `http.ts`
 * rewrites them to strings first; comparing to the raw text proves the digits
 * came from the wire rather than from a lossy round-trip.
 */
function expectRawC5gameId(got: unknown): void {
  expect(typeof got).toBe("string");
  expect(new RegExp(`"c5game"\\s*:\\s*${got}\\b`).test(schemaRaw)).toBe(true);
}

describe("client.schema", () => {
  it("GETs /v1/schema and parses the catalog envelope", async () => {
    const { mock, client } = makeClient();

    const res = await client.schema();

    expect(mock.lastCall().method).toBe("GET");
    expect(mock.lastCall().path).toBe("/v1/schema");
    // Query parameters are not allowed on this endpoint; the SDK never adds any.
    expect(mock.lastCall().url).not.toContain("?");

    expectSameAt(res.schema_version, rawSchema, "schema_version");
    // generation_id names the immutable generation the API and the site-data
    // artifacts share.
    expectSameAt(res.generation_id, rawSchema, "generation_id");
    expectSameAt(res.generated_at, rawSchema, "generated_at");

    expectNumberAt(res.counts.items, rawSchema, "counts.items");
    expect(res.counts.items).toBe(Object.keys(res.items).length);
    expectNumberAt(res.counts.by_category.skin, rawSchema, "counts.by_category.skin");
    expectNumberAt(res.counts.collections, rawSchema, "counts.collections");
    expect(res.counts.collections).toBe(Object.keys(res.collections ?? {}).length);

    expectSameAt(res.rarities?.[0].key, rawSchema, "rarities.0.key");
    expect(res.rarities).toHaveLength(arrayAt(rawSchema, "rarities").length);

    // Every collection parses through verbatim, including the optional
    // steam_image that only some carry.
    for (const name of Object.keys(objectAt(rawSchema, "collections"))) {
      expectSameAt(res.collections?.[name], rawSchema, `collections.${name}`);
    }

    const ak = res.items[AK];
    const rawAk = objectAt(rawSchema, `items.${AK}`);
    expectNumberAt(ak.paint_index, rawAk, "paint_index");
    expectNumberAt(ak.def_index, rawAk, "def_index");
    expectNumberAt(ak.ids?.buff, rawAk, "ids.buff");
    expectNumberAt(ak.float_range?.min, rawAk, "float_range.min");
    // wear_float_range is float_range clamped to this row's wear bracket.
    expectSameAt(ak.wear_float_range, rawAk, "wear_float_range");
    expectSameAt(ak.is_tradable, rawAk, "is_tradable");
    // Optional fields are absent when empty, but `false` is KEPT.
    expect("souvenir" in ak).toBe(true);
    expectSameAt(ak.souvenir, rawAk, "souvenir");
    expectSameAt(ak.stattrak, rawAk, "stattrak");
    expectSameAt(ak.has_souvenir, rawAk, "has_souvenir");
  });

  it("carries released_at / update_name / announcement_url on announced collections", async () => {
    const { client } = makeClient();

    const res = await client.schema();

    // A collection whose release the Valve announcement proved carries all
    // three fields together; the rest carry none of them.
    const announced = Object.entries(res.collections ?? {}).filter(
      ([, collection]) => collection.released_at !== undefined,
    );
    expect(announced.length).toBeGreaterThan(0);
    for (const [name, collection] of announced) {
      expectSameAt(collection.released_at, rawSchema, `collections.${name}.released_at`);
      expectSameAt(collection.update_name, rawSchema, `collections.${name}.update_name`);
      expectSameAt(collection.announcement_url, rawSchema, `collections.${name}.announcement_url`);
      // release_date (YYYY-MM-DD) still travels alongside the instant.
      expectSameAt(collection.release_date, rawSchema, `collections.${name}.release_date`);
    }
    for (const [name, collection] of Object.entries(res.collections ?? {})) {
      if (collection.released_at !== undefined) {
        continue;
      }
      expectAbsentAt(collection.update_name, rawSchema, `collections.${name}.update_name`);
      expectAbsentAt(
        collection.announcement_url,
        rawSchema,
        `collections.${name}.announcement_url`,
      );
    }
  });

  it("keeps absent optionals absent and models variant stubs + back-links", async () => {
    const { client } = makeClient();

    const res = await client.schema();

    // Doppler BASE row: paint_index is ABSENT (the phase stubs carry their own).
    const base = res.items[DOPPLER];
    const rawBase = objectAt(rawSchema, `items.${DOPPLER}`);
    expect("paint_index" in base).toBe(false);
    expectAbsentAt(base.paint_index, rawBase, "paint_index");
    expectSameAt(base.has_souvenir, rawBase, "has_souvenir"); // false is kept, not dropped

    const stubs = base.variants ?? [];
    expect(stubs).toHaveLength(arrayAt(rawBase, "variants").length);
    stubs.forEach((stub, i) => {
      expectSameAt(stub, rawBase, `variants.${i}`);
      expectNumberAt(stub.paint_index, rawBase, `variants.${i}.paint_index`);
      expectSameAt(stub.phase, rawBase, `variants.${i}.phase`);
    });

    // Phase 2 CHILD row: back-link to the base plus its own phase/color/paint.
    const child = res.items[DOPPLER_P2];
    const rawChild = objectAt(rawSchema, `items.${DOPPLER_P2}`);
    expect(child.variant?.of).toBe(DOPPLER);
    expectSameAt(child.variant?.family, rawChild, "variant.family");
    expectSameAt(child.phase, rawChild, "phase");
    expectSameAt(child.color, rawChild, "color");
    expectNumberAt(child.paint_index, rawChild, "paint_index");

    // Case Hardened base: keeps its paint_index; the stub inherits it and has
    // NO phase/color keys at all.
    const ch = res.items[CASE_HARDENED];
    const rawCh = objectAt(rawSchema, `items.${CASE_HARDENED}`);
    expectNumberAt(ch.paint_index, rawCh, "paint_index");
    const chStubs = ch.variants ?? [];
    expectSameAt(chStubs[0].name, rawCh, "variants.0.name");
    expectSameAt(chStubs[0].family, rawCh, "variants.0.family");
    expectNumberAt(chStubs[0].paint_index, rawCh, "variants.0.paint_index");
    expect(chStubs[0].paint_index).toBe(ch.paint_index); // inherited from the base
    expect("phase" in chStubs[0]).toBe(false);
    expect("color" in chStubs[0]).toBe(false);

    // Sticker: skin-only / wear-only keys simply do not exist.
    const sticker = res.items[STICKER];
    const rawSticker = objectAt(rawSchema, `items.${STICKER}`);
    expectSameAt(sticker.finish, rawSticker, "finish");
    expectNumberAt(sticker.def_index, rawSticker, "def_index");
    expect("wears" in sticker).toBe(false);
    expect("wear_float_range" in sticker).toBe(false);
    expect("weapon" in sticker).toBe(false);
    expect("collections" in sticker).toBe(false);
    expectRawC5gameId(sticker.ids?.c5game);

    const container = res.items[CONTAINER];
    expectNumberAt(container.def_index, rawSchema, `items.${CONTAINER}.def_index`);
    expectRawC5gameId(container.ids?.c5game);

    // The schema envelope has no currency / response_time.
    expect("currency" in res).toBe(false);
    expect("response_time" in res).toBe(false);
    expect(jsonPath(rawSchema, "currency")).toBeUndefined();
  });

  it("quotes only the ids.c5game integer and leaves every other number alone", async () => {
    const big = "808836530722177024";
    // JSON.stringify cannot emit an integer past 2^53, so splice the digits in.
    const raw = JSON.stringify({
      schema_version: "v3",
      generated_at: "t",
      counts: { items: 2, by_category: { c5game: 7 }, collections: 0 },
      items: {
        A: { market_hash_name: "A", ids: { buff: 1, c5game: 0 }, def_index: 3 },
        B: { market_hash_name: "B", ids: { c5game: 1.5 } },
      },
    }).replace('"c5game":0', `"c5game":${big}`);
    const mock = createMockFetch();
    mock.on("GET", "/v1/schema", spec({ status: 200, rawBody: raw }));
    const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch });

    const res = await client.schema();

    expect(res.items.A.ids?.c5game).toBe(big);
    expect(res.items.A.ids?.buff).toBe(1);
    expect(res.items.A.def_index).toBe(3);
    // A c5game key outside an ids object is not an id and stays a number.
    expect(res.counts.by_category.c5game).toBe(7);
    // A non-integer token is never split into invalid JSON.
    expect(res.items.B.ids?.c5game as unknown).toBe(1.5);
  });

  it("sends the bearer key and gzip header", async () => {
    const { mock, client } = makeClient("demo_throwaway");

    await client.schema();

    expect(mock.calls).toHaveLength(1);
    expect(mock.lastCall().headers.authorization).toBe("Bearer demo_throwaway");
    expect(mock.lastCall().headers["accept-encoding"]).toBe("gzip");
    // GET - no JSON body, so no content-type header.
    expect(mock.lastCall().headers["content-type"]).toBeUndefined();
  });
});
