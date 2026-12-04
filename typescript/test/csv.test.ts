import { describe, expect, it } from "vitest";
import { ROWS } from "../src/generated/spec.js";
import { type LatestPricesResponse, rowsToCsv, toCsv, toRows } from "../src/index.js";
import { loadFixture } from "./support/loadFixture.js";

/** The one cell rowsToCsv writes for `value`. */
function cellOf(value: unknown): string {
  return rowsToCsv(["x"], [{ x: value as number }]).slice("x\r\n".length, -2);
}

describe("CSV cells (R31)", () => {
  it("writes numbers in shortest round-trip plain decimal, as codegen/rows_ref.py does", () => {
    // Expected text from rows_ref.cell() for the same doubles.
    const cases: [number, string][] = [
      [1e-7, "0.0000001"],
      [1.5e-7, "0.00000015"],
      [-1e-7, "-0.0000001"],
      [1e-6, "0.000001"],
      [1.2345e-6, "0.0000012345"],
      [1.23e-18, "0.00000000000000000123"],
      [1e21, "1000000000000000000000"],
      [-1e21, "-1000000000000000000000"],
      [1.2345e25, "12345000000000000000000000"],
      [1e20, "100000000000000000000"],
      [123456789012345680000, "123456789012345680000"],
      [0.1, "0.1"],
      [0.30000000000000004, "0.30000000000000004"],
      [142.0, "142"],
      [100, "100"],
      [-0, "0"],
      [0, "0"],
      [1234567.5, "1234567.5"],
      [9007199254740992, "9007199254740992"],
    ];
    for (const [value, text] of cases) {
      expect(cellOf(value), String(value)).toBe(text);
    }
    expect(cellOf(5e-324)).toBe(`0.${"0".repeat(323)}5`);
  });

  it("writes booleans, null and undefined, and strings as is", () => {
    expect(cellOf(true)).toBe("true");
    expect(cellOf(false)).toBe("false");
    expect(cellOf(null)).toBe("");
    expect(cellOf(undefined)).toBe("");
    expect(cellOf("1057744043233132544")).toBe("1057744043233132544");
  });

  it("quotes a cell holding a comma, quote, CR or LF and doubles its quotes", () => {
    expect(cellOf('he said "hi", ok')).toBe('"he said ""hi"", ok"');
    expect(cellOf("line1\nline2")).toBe('"line1\nline2"');
    expect(cellOf("a\rb")).toBe('"a\rb"');
    expect(cellOf("a,b")).toBe('"a,b"');
    expect(cellOf("plain text")).toBe("plain text");
  });

  it("rejects a value that is not a scalar", () => {
    expect(() => cellOf({})).toThrow(TypeError);
    expect(() => cellOf([1])).toThrow(TypeError);
  });
});

describe("rowsToCsv", () => {
  it("writes the given columns in order, empty for a missing one, ignoring other keys", () => {
    const rows = [{ a: 1, b: "x", extra: 9 }, { b: "y", a: 2 }, { c: true }];
    expect(rowsToCsv(["a", "b", "c"], rows)).toBe("a,b,c\r\n1,x,\r\n2,y,\r\n,,true\r\n");
  });

  it("writes the header alone when there are no rows", () => {
    expect(rowsToCsv(["a", "b"], [])).toBe("a,b\r\n");
  });
});

describe("toCsv", () => {
  it("writes the header from the rows table, then one CRLF line per row of toRows", () => {
    const latest = loadFixture<LatestPricesResponse>("latest-prices");
    const rows = toRows(latest, "LatestPricesResponse");
    const csv = toCsv(latest, "LatestPricesResponse");
    const lines = csv.split("\r\n");

    expect(csv.endsWith("\r\n")).toBe(true);
    expect(lines).toHaveLength(rows.length + 2);
    expect(lines[0]).toBe(ROWS.LatestPricesResponse.columns.map((c) => c.name).join(","));
    expect(csv).toBe(rowsToCsv(Object.keys(rows[0]), rows));
  });

  it("writes the header alone for a response with no rows", () => {
    const empty = { market_hash_name: "A", currency: "USD", sales: [], page: {} };
    const header = ROWS.CSFloatSalesResponse.columns.map((c) => c.name).join(",");

    expect(toRows(empty, "CSFloatSalesResponse")).toEqual([]);
    expect(toCsv(empty, "CSFloatSalesResponse")).toBe(`${header}\r\n`);
  });
});
