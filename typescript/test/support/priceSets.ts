import { ASK_ONLY_SOURCES, type PriceEntry, SOURCES, type Source } from "../../src/index.js";
import { type JsonObject, jsonPath } from "./fixtureJson.js";

/**
 * The sources a RAW fixture price set actually carries. Base items are dense
 * and variants are sparse, and which sources reach a variant changes as
 * collection coverage changes, so tests derive the list instead of freezing it.
 */
export function presentSources(rawSet: unknown): Source[] {
  return SOURCES.filter((source) => {
    const slot = jsonPath(rawSet, source);
    return typeof slot === "object" && slot !== null;
  });
}

/**
 * The best-of entry expected from a RAW fixture price set: the minimum `ask`
 * across every source present, or the maximum `bid` across the bid-bearing
 * ones, with ties resolving in canonical {@link SOURCES} order. Returns `null`
 * when no source carries the field.
 *
 * Comparing `bestAskEntry`/`bestBidEntry` against this asserts the SELECTION
 * RULE rather than a captured winner, so a recapture that reshuffles who is
 * cheapest does not break the test. Which sources are bid-bearing is pinned
 * separately in `test/types-strict.test.ts`.
 */
export function expectedBest(rawSet: unknown, field: "ask" | "bid"): PriceEntry | null {
  const candidates =
    field === "ask" ? SOURCES : SOURCES.filter((source) => !ASK_ONLY_SOURCES.includes(source));
  let best: PriceEntry | null = null;
  for (const source of candidates) {
    if (source === "csmoney_trade") continue;
    const slot = jsonPath(rawSet, source);
    if (typeof slot !== "object" || slot === null) {
      continue;
    }
    const price = (slot as JsonObject)[field];
    if (typeof price !== "number") {
      continue;
    }
    if (best === null || (field === "ask" ? price < best.price : price > best.price)) {
      best = {
        source,
        price,
        updated_at: ((slot as JsonObject).updated_at as string | null) ?? null,
        collected_at: ((slot as JsonObject).collected_at as string | null) ?? null,
      };
    }
  }
  return best;
}
