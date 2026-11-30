/**
 * Conformance runner: executes every case in ../conformance/cases
 * against the real Client, following conformance/README.md.
 *
 * Responses come from a real HTTP server on 127.0.0.1 and requests go through
 * the platform fetch, so gzip, corrupt gzip and connection resets behave as
 * they do in production. The client gets a recording sleeper (retry delays
 * are asserted, never waited) and a fixed clock when the case sets `now`.
 */
import { readFileSync, readdirSync } from "node:fs";
import { type IncomingMessage, type Server, type ServerResponse, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { OPERATIONS } from "../src/generated/spec.js";
import {
  AuthenticationError,
  Client,
  type ClientConfig,
  Cs2shError,
  NotFoundError,
  PermissionDeniedError,
  RateLimitError,
  ServerError,
  TransportError,
  UsageError,
  ValidationError,
  toCsv,
  toRows,
} from "../src/index.js";
import { metaOf } from "../src/meta.js";

const here = dirname(fileURLToPath(import.meta.url));
const CASES_DIR = join(here, "..", "..", "conformance", "cases");
const FIXTURES_DIR = join(here, "fixtures");
const KEY_ENV = "CS2SH_API_KEY";

/**
 * Cases this runner skips, each with the reason and the case fix reported to
 * the coordinator. Empty: every case runs.
 */
const SKIPPED: Record<string, string> = {};

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type JsonObject = { [key: string]: Json };

interface ResultCheck {
  path: (string | number)[];
  equals?: Json;
  count?: number;
  present?: boolean;
  integer_text?: string;
}

interface CannedResponse {
  status?: number;
  headers?: Record<string, string>;
  body?: Json;
  body_fixture?: string;
  body_text?: string;
  encoding?: "gzip" | "identity" | "corrupt_gzip";
  transport_error?: string;
}

interface ExpectedRequest {
  method: string;
  path: string;
  query?: [string, string][];
  json?: Json;
  headers?: Record<string, string>;
  headers_absent?: string[];
}

interface Case {
  id: string;
  description: string;
  operation: string;
  mode?: "call" | "pages" | "iter" | "follow" | "rows";
  take?: number;
  depends_on_unreleased: boolean;
  client?: {
    api_key?: string | null;
    env?: Record<string, string>;
    max_retries?: number;
    retry_after_cap_seconds?: number;
    now?: string;
  };
  params: JsonObject;
  responses: CannedResponse[];
  expect: {
    requests: ExpectedRequest[];
    result?: ResultCheck[];
    meta?: Record<string, Json>;
    rows?: { count: number; lines: Record<string, string> };
    error?: Record<string, Json>;
    sleeps?: ({ seconds: number } | { min: number; max: number })[];
  };
}

// ---------------------------------------------------------------------------
// Case loading and substitutions
// ---------------------------------------------------------------------------

function fixtureText(file: string): string {
  return readFileSync(join(FIXTURES_DIR, file), "utf8");
}

function valueAt(root: unknown, path: readonly (string | number)[]): unknown {
  let current = root;
  for (const key of path) {
    if (typeof current !== "object" || current === null) {
      return undefined;
    }
    current = (current as Record<string | number, unknown>)[key];
  }
  return current;
}

/** Expand `$items` (inside an array it splices) and `$fixture` everywhere. */
function substitute(value: Json): Json {
  if (Array.isArray(value)) {
    const out: Json[] = [];
    for (const element of value) {
      if (isObject(element) && "$items" in element) {
        out.push(...expandItems(element.$items as JsonObject));
      } else {
        out.push(substitute(element));
      }
    }
    return out;
  }
  if (isObject(value)) {
    if ("$items" in value) {
      return expandItems(value.$items as JsonObject);
    }
    if ("$fixture" in value) {
      const ref = value.$fixture as { file: string; path: (string | number)[] };
      return valueAt(JSON.parse(fixtureText(ref.file)), ref.path) as Json;
    }
    const out: JsonObject = {};
    for (const [key, element] of Object.entries(value)) {
      out[key] = substitute(element);
    }
    return out;
  }
  return value;
}

function expandItems(spec: JsonObject): string[] {
  const { prefix, start, count, width } = spec as {
    prefix: string;
    start: number;
    count: number;
    width: number;
  };
  return Array.from(
    { length: count },
    (_, i) => `${prefix}${String(start + i).padStart(width, "0")}`,
  );
}

function isObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function loadCases(): Case[] {
  return readdirSync(CASES_DIR)
    .filter((file) => file.endsWith(".json"))
    .sort()
    .map((file) => {
      const raw = JSON.parse(readFileSync(join(CASES_DIR, file), "utf8")) as Case;
      return {
        ...raw,
        params: substitute(raw.params) as JsonObject,
        responses: substitute(raw.responses as unknown as Json) as unknown as CannedResponse[],
        expect: substitute(raw.expect as unknown as Json) as unknown as Case["expect"],
      };
    });
}

// ---------------------------------------------------------------------------
// The mock server
// ---------------------------------------------------------------------------

interface Captured {
  method: string;
  path: string;
  query: [string, string][];
  headers: IncomingMessage["headers"];
  body: string;
}

let server: Server;
let baseUrl: string;
let queue: CannedResponse[] = [];
let captured: Captured[] = [];
let overflow = 0;

function serve(canned: CannedResponse, req: IncomingMessage, res: ServerResponse): void {
  if (canned.transport_error !== undefined) {
    req.socket.destroy();
    return;
  }
  const status = canned.status ?? 200;
  const headers: Record<string, string> = { ...canned.headers };
  let bytes: Buffer = Buffer.alloc(0);
  if (canned.body !== undefined) {
    bytes = Buffer.from(JSON.stringify(canned.body));
    headers["Content-Type"] = "application/json";
  } else if (canned.body_fixture !== undefined) {
    bytes = readFileSync(join(FIXTURES_DIR, canned.body_fixture));
    headers["Content-Type"] = "application/json";
  } else if (canned.body_text !== undefined) {
    bytes = Buffer.from(canned.body_text);
  }
  const encoding = canned.encoding ?? (status >= 200 && status < 300 ? "gzip" : "identity");
  if (encoding === "gzip") {
    bytes = gzipSync(bytes);
    headers["Content-Encoding"] = "gzip";
  } else if (encoding === "corrupt_gzip") {
    headers["Content-Encoding"] = "gzip";
  }
  headers["Content-Length"] = String(bytes.length);
  res.writeHead(status, headers);
  res.end(bytes);
}

beforeAll(async () => {
  server = createServer((req, res) => {
    const chunks: Buffer[] = [];
    req.on("data", (chunk: Buffer) => chunks.push(chunk));
    req.on("end", () => {
      const url = new URL(req.url ?? "/", "http://localhost");
      captured.push({
        method: req.method ?? "",
        path: url.pathname,
        query: [...url.searchParams.entries()],
        headers: req.headers,
        body: Buffer.concat(chunks).toString("utf8"),
      });
      const canned = queue.shift();
      if (canned === undefined) {
        overflow += 1;
        res.writeHead(599, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: "conformance_overflow", message: "no canned response" }));
        return;
      }
      serve(canned, req, res);
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

afterAll(async () => {
  server.closeAllConnections();
  await new Promise<void>((resolve) => server.close(() => resolve()));
});

// ---------------------------------------------------------------------------
// Running a case
// ---------------------------------------------------------------------------

function camel(name: string): string {
  return name.replace(/_([a-z0-9])/g, (_, c: string) => c.toUpperCase());
}

/** The client member for an operation id: namespace path, then the camel-cased method. */
function resolveOperation(client: Client, id: string): unknown {
  const parts = id.split(".");
  let target: unknown = client;
  for (const part of parts.slice(0, -1)) {
    target = (target as Record<string, unknown>)[part];
  }
  const method = (target as Record<string, unknown>)[camel(parts[parts.length - 1])];
  if (typeof method !== "function") {
    throw new Error(`no client method for ${id}`);
  }
  return typeof method === "function" && "pages" in method ? method : method.bind(target);
}

async function take<T>(iterable: AsyncIterable<T>, limit: number | undefined): Promise<T[]> {
  const out: T[] = [];
  if (limit === 0) return out;
  for await (const element of iterable) {
    out.push(element);
    if (limit !== undefined && out.length >= limit) break;
  }
  return out;
}

interface RowsOutcome {
  count: number;
  csv: string;
}

/** `rows` mode: the call's result through the flattener and the CSV writer. */
function flatten(result: unknown): RowsOutcome {
  const response = result as object;
  return { count: toRows(response).length, csv: toCsv(response) };
}

async function execute(client: Client, c: Case): Promise<unknown> {
  const mode = c.mode ?? "call";
  if (mode === "follow") {
    return client.live.follow(c.params as { path: string; body: Record<string, unknown> });
  }
  const spec = OPERATIONS[c.operation as keyof typeof OPERATIONS];
  const method = resolveOperation(client, c.operation) as ((...args: unknown[]) => unknown) & {
    pages?: (params: unknown) => AsyncIterable<unknown>;
    iter?: (params: unknown) => AsyncIterable<unknown>;
  };
  const args = "paramsIn" in spec ? [c.params] : [];
  if (mode === "pages") {
    if (!method.pages) throw new Error(`${c.operation} has no pages()`);
    return take(method.pages(c.params), c.take);
  }
  if (mode === "iter") {
    if (!method.iter) throw new Error(`${c.operation} has no iter()`);
    return take(method.iter(c.params), c.take);
  }
  const result = await method(...args);
  return mode === "rows" ? flatten(result) : result;
}

function checkRows(
  outcome: RowsOutcome,
  expected: { count: number; lines: Record<string, string> },
) {
  expect(outcome.count, "rows count").toBe(expected.count);
  expect(outcome.csv.endsWith("\r\n"), "CSV ends with CRLF").toBe(true);
  const lines = outcome.csv.slice(0, -2).split("\r\n");
  expect(lines.length, "CSV lines").toBe(expected.count + 1);
  for (const [index, want] of Object.entries(expected.lines)) {
    const n = Number(index);
    expect(lines.at(n), `CSV line ${index}`).toBe(want);
  }
}

const ERROR_CLASSES: Record<string, (err: unknown) => boolean> = {
  validation: (e) => e instanceof ValidationError,
  auth: (e) => e instanceof AuthenticationError,
  forbidden: (e) => e instanceof PermissionDeniedError,
  not_found: (e) => e instanceof NotFoundError,
  rate_limited: (e) => e instanceof RateLimitError,
  server: (e) => e instanceof ServerError,
  transport: (e) => e instanceof TransportError,
  usage: (e) => e instanceof UsageError,
  api: (e) => e instanceof Cs2shError && e.constructor === Cs2shError && (e.status ?? 0) >= 400,
};

/** Deep JSON equality; numbers compare numerically. */
function jsonEqual(actual: unknown, expected: unknown): boolean {
  if (typeof expected === "number") {
    return typeof actual === "number" && actual === expected;
  }
  if (expected === null || typeof expected !== "object") {
    return actual === expected;
  }
  if (Array.isArray(expected)) {
    return (
      Array.isArray(actual) &&
      actual.length === expected.length &&
      expected.every((element, i) => jsonEqual(actual[i], element))
    );
  }
  if (!isObject(actual)) return false;
  const keys = Object.keys(expected);
  return (
    keys.length === Object.keys(actual).length &&
    keys.every((key) => key in actual && jsonEqual(actual[key], (expected as JsonObject)[key]))
  );
}

/** The result as it serializes to JSON: wire names, unknown fields, no meta. */
function asJson(value: unknown): unknown {
  return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
}

const CHECK_KINDS: ReadonlySet<string> = new Set(["equals", "count", "present", "integer_text"]);

function checkResult(label: string, value: unknown, checks: ResultCheck[]): void {
  const json = asJson(value);
  for (const check of checks) {
    const at = valueAt(json, check.path);
    const where = `${label} ${JSON.stringify(check.path)}`;
    const kinds = Object.keys(check).filter((key) => key !== "path");
    expect(
      kinds.length > 0 && kinds.every((key) => CHECK_KINDS.has(key)),
      `${where}: malformed check ${JSON.stringify(check)}`,
    ).toBe(true);
    if ("equals" in check) {
      expect(jsonEqual(at, check.equals), `${where} equals ${JSON.stringify(check.equals)}`).toBe(
        true,
      );
    }
    if (check.count !== undefined) {
      const size = Array.isArray(at) ? at.length : isObject(at) ? Object.keys(at).length : -1;
      expect(size, `${where} count`).toBe(check.count);
    }
    if (check.present !== undefined) {
      expect(at !== undefined && at !== null, `${where} present`).toBe(check.present);
    }
    if (check.integer_text !== undefined) {
      const text =
        typeof at === "string" && /^-?\d+$/.test(at)
          ? at
          : typeof at === "number" && Number.isSafeInteger(at)
            ? String(at)
            : undefined;
      expect(text, `${where} integer_text`).toBe(check.integer_text);
    }
  }
}

function checkMeta(value: unknown, expected: Record<string, Json>): void {
  const meta = metaOf(value);
  expect(meta, "meta").toBeDefined();
  const rate = meta?.rateLimit;
  const actual: Record<string, unknown> = {
    request_id: meta?.requestId ?? null,
    status: meta?.status ?? null,
    rate_limit_limit: rate?.limit ?? null,
    rate_limit_remaining: rate?.remaining ?? null,
    rate_limit_reset: rate?.reset ?? null,
    live_demo_limit: rate?.demoLimit ?? null,
    live_demo_remaining: rate?.demoRemaining ?? null,
  };
  for (const [key, want] of Object.entries(expected)) {
    expect(actual[key], `meta.${key}`).toEqual(want);
  }
}

function checkError(err: unknown, expected: Record<string, Json>): void {
  const cls = expected.class as string | undefined;
  if (cls !== undefined) {
    expect(ERROR_CLASSES[cls](err), `error class ${cls}, got ${String(err)}`).toBe(true);
  }
  const e = err as Cs2shError;
  const fields: Record<string, unknown> = {
    status: e.status ?? null,
    code: e.code ?? null,
    retry_after: e.retryAfter ?? null,
    details_code: e.detailsCode ?? null,
    field: e.field ?? null,
    allowed_values: e.allowedValues ?? null,
    request_id: e.requestId ?? null,
  };
  for (const [key, want] of Object.entries(expected)) {
    if (key === "class") continue;
    if (key === "partial") {
      if (want === null) {
        expect(e.partial ?? null, "partial").toBeNull();
      } else {
        expect(e.partial, "partial").toBeDefined();
        checkResult("partial", e.partial, want as unknown as ResultCheck[]);
      }
      continue;
    }
    expect(key in fields, `unknown error check ${key}`).toBe(true);
    expect(fields[key], `error.${key}`).toEqual(want);
  }
}

function header(req: Captured, name: string): string | undefined {
  const value = req.headers[name.toLowerCase()];
  return Array.isArray(value) ? value.join(", ") : value;
}

function sortedPairs(pairs: [string, string][]): [string, string][] {
  return [...pairs].sort(([ak, av], [bk, bv]) =>
    ak === bk ? (av < bv ? -1 : av > bv ? 1 : 0) : ak < bk ? -1 : 1,
  );
}

function checkRequests(c: Case, effectiveKey: string, auth: boolean): void {
  const expected = c.expect.requests;
  expect(overflow, "requests beyond the canned responses").toBe(0);
  expect(
    captured.map((r) => `${r.method} ${r.path}`),
    "request count and order",
  ).toEqual(expected.map((r) => `${r.method} ${r.path}`));
  expected.forEach((want, i) => {
    const got = captured[i];
    const label = `request ${i}`;
    expect(sortedPairs(got.query), `${label} query`).toEqual(sortedPairs(want.query ?? []));
    if (want.json === undefined) {
      expect(got.body, `${label} has no body`).toBe("");
    } else {
      const body = JSON.parse(got.body) as unknown;
      expect(jsonEqual(body, want.json), `${label} json ${got.body}`).toBe(true);
      expect(header(got, "content-type"), `${label} content-type`).toBe("application/json");
    }
    expect(header(got, "accept-encoding"), `${label} accept-encoding`).toBe("gzip");
    const absent = want.headers_absent ?? [];
    if (auth && !absent.some((h) => h.toLowerCase() === "authorization")) {
      expect(header(got, "authorization"), `${label} authorization`).toBe(`Bearer ${effectiveKey}`);
    }
    for (const [name, value] of Object.entries(want.headers ?? {})) {
      expect(header(got, name), `${label} header ${name}`).toBe(value);
    }
    for (const name of absent) {
      expect(header(got, name), `${label} header ${name} absent`).toBeUndefined();
    }
  });
}

function checkSleeps(actualMs: number[], expected: Case["expect"]["sleeps"] = []): void {
  const seconds = actualMs.map((ms) => ms / 1_000);
  expect(seconds.length, `sleeps ${JSON.stringify(seconds)}`).toBe(expected.length);
  expected.forEach((want, i) => {
    if ("seconds" in want) {
      expect(seconds[i], `sleep ${i}`).toBeCloseTo(want.seconds, 9);
    } else {
      expect(seconds[i], `sleep ${i} >= min`).toBeGreaterThanOrEqual(want.min);
      expect(seconds[i], `sleep ${i} <= max`).toBeLessThanOrEqual(want.max);
    }
  });
}

async function runCase(c: Case): Promise<void> {
  queue = [...c.responses];
  captured = [];
  overflow = 0;
  const sleeps: number[] = [];
  const settings = c.client ?? {};
  const savedKey = process.env[KEY_ENV];
  delete process.env[KEY_ENV];
  for (const [name, value] of Object.entries(settings.env ?? {})) {
    process.env[name] = value;
  }
  try {
    const explicitKey = settings.api_key === undefined ? "test-key" : settings.api_key;
    const config: ClientConfig = {
      baseUrl,
      sleep: async (ms) => {
        sleeps.push(ms);
      },
    };
    if (explicitKey !== null) config.apiKey = explicitKey;
    if (settings.max_retries !== undefined) config.maxRetries = settings.max_retries;
    if (settings.retry_after_cap_seconds !== undefined) {
      config.maxRetryAfterMs = settings.retry_after_cap_seconds * 1_000;
    }
    if (settings.now !== undefined) {
      const now = Date.parse(settings.now);
      config.now = () => now;
    }
    const client = new Client(config);
    const effectiveKey = explicitKey || settings.env?.[KEY_ENV] || "";
    const auth =
      c.operation === "live.follow" ||
      (OPERATIONS[c.operation as keyof typeof OPERATIONS]?.auth ?? true);

    let result: unknown;
    let error: unknown;
    let failed = false;
    try {
      result = await execute(client, c);
    } catch (err) {
      failed = true;
      error = err;
    }

    if (c.expect.error !== undefined) {
      expect(
        failed,
        `expected an error, got ${JSON.stringify(asJson(result))?.slice(0, 200)}`,
      ).toBe(true);
      checkError(error, c.expect.error);
    } else {
      if (failed) throw error;
      if ((c.mode ?? "call") === "rows") {
        expect(c.expect.rows, "rows mode expects rows").toBeDefined();
        checkRows(result as RowsOutcome, c.expect.rows ?? { count: -1, lines: {} });
      } else {
        checkResult("result", result, c.expect.result ?? []);
        if (c.expect.meta !== undefined) checkMeta(result, c.expect.meta);
      }
    }
    checkRequests(c, effectiveKey, auth);
    checkSleeps(sleeps, c.expect.sleeps);
  } finally {
    for (const name of Object.keys(settings.env ?? {})) delete process.env[name];
    if (savedKey !== undefined) process.env[KEY_ENV] = savedKey;
  }
}

const cases = loadCases();

describe("conformance", () => {
  for (const c of cases) {
    const skip = SKIPPED[c.id];
    const test = skip ? it.skip : it;
    test(`${c.id}${c.depends_on_unreleased ? " (unreleased)" : ""}: ${c.description}`, () =>
      runCase(c));
  }
});
