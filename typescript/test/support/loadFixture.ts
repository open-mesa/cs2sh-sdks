import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const fixturesDir = join(here, "..", "fixtures");

/**
 * Load a golden fixture from `test/fixtures` as a parsed, typed JSON value.
 *
 * The `.json` suffix is optional: `loadFixture("health")` and
 * `loadFixture("health.json")` are equivalent. The returned value is a fresh
 * parse on every call, so tests may mutate the result without bleeding state
 * into other tests.
 *
 * @example
 *   const resp = loadFixture<LatestPricesResponse>("latest-prices");
 */
export function loadFixture<T = unknown>(name: string): T {
  return JSON.parse(loadFixtureRaw(name)) as T;
}

export function loadFixtureRaw(name: string): string {
  const file = name.endsWith(".json") ? name : `${name}.json`;
  return readFileSync(join(fixturesDir, file), "utf8");
}

/** Absolute path to the local fixtures directory (handy for ad-hoc reads). */
export const FIXTURES_DIR = fixturesDir;
