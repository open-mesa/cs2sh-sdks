/**
 * CSV under conformance rule R31: a header line of the column names, then one
 * line per row, every line (the last included) ending CRLF. Cells: `null`
 * and `undefined` are empty; strings as is; booleans `true`/`false`; numbers
 * in their shortest round-trip decimal form in plain notation, with no
 * exponent and no trailing `.0` (`1e-7` is `0.0000001`, `-0` is `0`). Large
 * integers arrive as decimal text, so every digit is kept. A cell holding a
 * comma, a double quote, CR or LF is quoted, its quotes doubled.
 */
import { type Scalar, toTable } from "./rows.js";

/**
 * A number in plain decimal. `Number.prototype.toString` already gives the
 * shortest round-trip digits; it switches to exponent notation below 1e-6
 * and from 1e21, so those are re-spelled without the exponent.
 */
function plainNumber(value: number): string {
  if (value === 0) return "0";
  const text = String(value);
  const e = text.indexOf("e");
  if (e === -1) return text;
  const sign = text.startsWith("-") ? "-" : "";
  const mantissa = text.slice(sign.length, e);
  const exponent = Number(text.slice(e + 1));
  const dot = mantissa.indexOf(".");
  const digits = dot === -1 ? mantissa : mantissa.slice(0, dot) + mantissa.slice(dot + 1);
  const point = (dot === -1 ? mantissa.length : dot) + exponent;
  if (point <= 0) return `${sign}0.${"0".repeat(-point)}${digits}`;
  if (point >= digits.length) return `${sign}${digits}${"0".repeat(point - digits.length)}`;
  return `${sign}${digits.slice(0, point)}.${digits.slice(point)}`;
}

function cell(value: unknown): string {
  let text: string;
  if (value === null || value === undefined) {
    text = "";
  } else if (typeof value === "string") {
    text = value;
  } else if (typeof value === "number") {
    text = plainNumber(value);
  } else if (typeof value === "boolean") {
    text = value ? "true" : "false";
  } else {
    throw new TypeError(
      `a CSV cell must be a string, number, boolean or null, not ${typeof value}`,
    );
  }
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

function line(cells: readonly unknown[]): string {
  return `${cells.map(cell).join(",")}\r\n`;
}

/**
 * The CSV of a response: its rows table's header, then one line per row of
 * {@link toRows}. A response with no rows gives the header line alone. Pass
 * the IR type name for a response not returned by this client.
 */
export function toCsv(response: object, type?: string): string {
  const { columns, rows } = toTable(response, type);
  const out = [line(columns)];
  for (const row of rows) out.push(line(row));
  return out.join("");
}

/**
 * The CSV of rows with explicit columns, for rows built or filtered by hand.
 * Each row is read by column name; a column a row lacks is an empty cell, and
 * a key that is not a column is left out. `rowsToCsv(columns, [])` is the
 * header line alone.
 */
export function rowsToCsv(
  columns: readonly string[],
  rows: readonly Readonly<Record<string, Scalar | undefined>>[],
): string {
  const out = [line(columns)];
  for (const row of rows) {
    out.push(
      line(
        columns.map((column) =>
          Object.prototype.hasOwnProperty.call(row, column) ? row[column] : undefined,
        ),
      ),
    );
  }
  return out.join("");
}
