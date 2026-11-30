import { expect } from "vitest";
import { loadFixtureRaw } from "./loadFixture.js";

/** A parsed JSON object, read positionally by dotted path. */
export type JsonObject = Record<string, unknown>;

/**
 * Load a fixture as a RAW, untyped JSON object.
 *
 * Pair this with {@link loadFixture} to assert that a parsed model field
 * carries the same value as its JSON key. Asserting the MAPPING rather than a
 * captured price keeps a test valid across fixture recaptures, which otherwise
 * break every hard-coded number at once.
 */
export function fixtureJson(name: string): JsonObject {
  return JSON.parse(loadFixtureRaw(name)) as JsonObject;
}

/**
 * Walk dot-separated keys and return the leaf, or `undefined` when any segment
 * is missing. A numeric segment indexes an array (`data.0.buff.open_ask`).
 * Keys containing dots are not supported.
 */
export function jsonPath(root: unknown, path: string): unknown {
  let cur: unknown = root;
  for (const key of path.split(".")) {
    if (typeof cur !== "object" || cur === null) {
      return undefined;
    }
    cur = (cur as JsonObject)[key];
  }
  return cur;
}

/** The object the fixture carries at `path`, asserted to be one. */
export function objectAt(root: unknown, path: string): JsonObject {
  const value = jsonPath(root, path);
  expect(typeof value, `fixture path "${path}" should hold an object`).toBe("object");
  expect(value, `fixture path "${path}" should not be null`).not.toBeNull();
  return value as JsonObject;
}

/** The array the fixture carries at `path`, asserted to be one. */
export function arrayAt(root: unknown, path: string): unknown[] {
  const value = jsonPath(root, path);
  expect(Array.isArray(value), `fixture path "${path}" should hold an array`).toBe(true);
  return value as unknown[];
}

/** Assert `got` equals the NUMBER the fixture carries at `path`. */
export function expectNumberAt(got: unknown, root: unknown, path: string): void {
  const want = jsonPath(root, path);
  expect(typeof want, `fixture path "${path}" should hold a number`).toBe("number");
  expect(got, `parsed value should mirror fixture path "${path}"`).toBe(want);
}

/**
 * Assert `got` deep-equals whatever non-null value the fixture carries at
 * `path`. Use for strings, booleans, and whole sub-objects.
 */
export function expectSameAt(got: unknown, root: unknown, path: string): void {
  const want = jsonPath(root, path);
  expect(want, `fixture path "${path}" should be present`).not.toBeUndefined();
  expect(want, `fixture path "${path}" should not be null`).not.toBeNull();
  expect(got, `parsed value should mirror fixture path "${path}"`).toEqual(want);
}

/**
 * Assert the fixture omits `path` (or holds null) AND `got` came out
 * null/undefined, so the test cannot silently pass on a fixture that gained
 * the field.
 */
export function expectAbsentAt(got: unknown, root: unknown, path: string): void {
  const want = jsonPath(root, path);
  expect(
    want ?? null,
    `fixture path "${path}" is present; this assertion assumes it is absent or null`,
  ).toBeNull();
  expect(got ?? null, `expected null/undefined for absent fixture path "${path}"`).toBeNull();
}

/**
 * Assert the fixture carries an EXPLICIT null at `path` (key present, value
 * null) and that it survived parsing as `null`, not `undefined`.
 */
export function expectNullAt(got: unknown, root: unknown, path: string): void {
  const want = jsonPath(root, path);
  expect(want, `fixture path "${path}" should be an explicit null`).toBeNull();
  expect(got, `an explicit JSON null should parse to null at "${path}"`).toBeNull();
}
