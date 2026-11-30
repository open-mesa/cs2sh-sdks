/**
 * The generic row flattener. It knows no endpoint by name: it walks the
 * generated `ROWS` table (the IR `rows` table) under conformance rules R29 and
 * R30, so the Go, Python and TypeScript SDKs give the same columns and rows
 * for the same response.
 *
 * - Only the response types in the table are accepted; any other response is
 *   a {@link UsageError}.
 * - Every row has every column of the table, in order; a missing value is
 *   `null`. Unknown wire fields never become columns.
 * - `root: items`: the `items` map in Unicode code point order, each item's
 *   base entry first (`variant` `""`), then its `variants` entries in the same
 *   order. `root: response`: the response is the one entry.
 * - Each entry is expanded through the table's `levels`: an `array` level
 *   gives one child per element, a `fields` level one per listed field that
 *   is present and not null. An empty first collection gives the entry no
 *   rows; an empty deeper one gives one row whose columns from that level down
 *   are null.
 *
 * Values are read by wire name and never converted: prices stay in the
 * response's `currency`, and `large_integer` fields stay decimal text. A value
 * that is not a scalar where the table expects one reads as `null`.
 */
import { UsageError } from "./errors.js";
import { ROWS } from "./generated/spec.js";
import type { RowsLevel, RowsSpec } from "./operation.js";
import { responseTypeOf } from "./runtime.js";

/** A row cell. */
export type Scalar = string | number | boolean | null;

/** One flattened row: every column of the response type, in column order. */
export type Row = Record<string, Scalar>;

/** The columns of a response type and its rows as arrays in column order. */
export interface Table {
  readonly columns: readonly string[];
  readonly rows: readonly (readonly Scalar[])[];
}

type Json = Record<string, unknown>;

/** One step of a chain below an entry: the child object and, for a `fields` level, its name. */
type Link = readonly [child: unknown, key: string | null];

const PADDING: Link = [null, null];

function isRecord(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** An own property, so a wire key never resolves through the prototype. */
function own(value: Json, key: string): unknown {
  return Object.prototype.hasOwnProperty.call(value, key) ? value[key] : undefined;
}

function at(value: unknown, path: readonly string[]): unknown {
  let current = value;
  for (const step of path) {
    if (!isRecord(current)) return null;
    current = own(current, step);
  }
  return current;
}

function scalar(value: unknown): Scalar {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean"
    ? value
    : null;
}

/**
 * Fold a UTF-16 code unit so that comparing folded units orders strings by
 * code point: surrogates (U+D800 to U+DFFF) move above U+E000 to U+FFFF.
 */
function fold(unit: number): number {
  if (unit >= 0xd800 && unit <= 0xdfff) return unit + 0x2000;
  if (unit >= 0xe000) return unit - 0x800;
  return unit;
}

/** Order strings by Unicode code point (UTF-8 byte order), not by UTF-16 unit. */
export function compareCodePoints(a: string, b: string): number {
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const x = a.charCodeAt(i);
    const y = b.charCodeAt(i);
    if (x !== y) return fold(x) - fold(y);
  }
  return a.length - b.length;
}

/** Every chain of links through `levels[depth..]` below `entry` (R30). */
function expand(entry: unknown, levels: readonly RowsLevel[], depth: number): Link[][] {
  if (depth === levels.length) return [[]];
  const level = levels[depth];
  const holder = isRecord(entry) ? own(entry, level.field) : undefined;
  const children: Link[] = [];
  if (level.kind === "array") {
    if (Array.isArray(holder)) {
      for (const element of holder) children.push([element, null]);
    }
  } else if (isRecord(holder)) {
    for (const key of level.keys) {
      const child = own(holder, key);
      if (child !== undefined && child !== null) children.push([child, key]);
    }
  }
  if (children.length === 0) {
    return depth === 0 ? [] : [Array.from({ length: levels.length - depth }, () => PADDING)];
  }
  const chains: Link[][] = [];
  for (const link of children) {
    for (const rest of expand(link[0], levels, depth + 1)) chains.push([link, ...rest]);
  }
  return chains;
}

function specOf(response: object, type: string | undefined): RowsSpec {
  const name = type ?? responseTypeOf(response);
  if (name === undefined) {
    throw new UsageError(
      "toRows needs a response returned by this client, or its IR type name as the second argument",
    );
  }
  const spec = Object.prototype.hasOwnProperty.call(ROWS, name) ? ROWS[name] : undefined;
  if (spec === undefined) {
    throw new UsageError(
      `${name} has no rows table; toRows accepts ${Object.keys(ROWS).join(", ")}`,
    );
  }
  return spec;
}

/**
 * Flatten a response into its table: the columns, and each row as an array
 * in column order. {@link toRows} and {@link toCsv} are built on it.
 */
export function toTable(response: object, type?: string): Table {
  const spec = specOf(response, type);
  const body = response as Json;
  const entries: [key: string | null, variant: string | null, entry: unknown][] = [];
  if (spec.root === "items") {
    const items = isRecord(body.items) ? body.items : {};
    for (const key of Object.keys(items).sort(compareCodePoints)) {
      const entry = items[key];
      entries.push([key, "", entry]);
      const variants = spec.variants && isRecord(entry) ? own(entry, "variants") : undefined;
      if (isRecord(variants)) {
        for (const variant of Object.keys(variants).sort(compareCodePoints)) {
          entries.push([key, variant, variants[variant]]);
        }
      }
    }
  } else {
    entries.push([null, null, response]);
  }

  const rows: Scalar[][] = [];
  for (const [key, variant, entry] of entries) {
    for (const chain of expand(entry, spec.levels, 0)) {
      const row: Scalar[] = [];
      for (const column of spec.columns) {
        switch (column.from) {
          case "key":
            row.push(key);
            break;
          case "variant":
            row.push(variant);
            break;
          case "response":
            row.push(scalar(at(response, column.path)));
            break;
          case "level_key":
            row.push(column.level === 0 ? null : chain[column.level - 1][1]);
            break;
          case "level":
            row.push(
              scalar(at(column.level === 0 ? entry : chain[column.level - 1][0], column.path)),
            );
            break;
        }
      }
      rows.push(row);
    }
  }
  return { columns: spec.columns.map((column) => column.name), rows };
}

/**
 * Flatten a response into rows, one object per row with every column of its
 * type in column order (R29, R30). A response returned by this client knows
 * its type; for one parsed some other way (from disk, say), pass the IR type
 * name (`"HistoryResponse"`, `"CSFloatSalesResponse"`, ...). A response type
 * without a rows table is a {@link UsageError}.
 */
export function toRows(response: object, type?: string): Row[] {
  const { columns, rows } = toTable(response, type);
  return rows.map((values) => {
    const row: Row = {};
    columns.forEach((column, index) => {
      row[column] = values[index];
    });
    return row;
  });
}
