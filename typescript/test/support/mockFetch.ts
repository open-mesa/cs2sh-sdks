import type { FetchLike } from "../../src/http.js";

/**
 * A single captured outbound request. Header names are lower-cased (they pass
 * through a `Headers` instance), so assert against `headers["authorization"]`,
 * `headers["accept-encoding"]`, `headers["content-type"]`, etc.
 */
export interface CapturedRequest {
  url: string;
  /** Pathname only; the query string is in {@link query}. */
  path: string;
  /** Raw query string without the leading `?` (`""` when there is none). */
  query: string;
  method: string;
  headers: Record<string, string>;
  /** Raw request body string (POST) or `undefined` (GET / no body). */
  rawBody: string | undefined;
  /** Parsed JSON body when the raw body is valid JSON, else `undefined`. */
  body: unknown;
}

/**
 * Describes a response (or behaviour) the mock should produce for one call.
 *
 * A bare object/array that is NOT a `MockResponseSpec` is treated as a `200`
 * JSON body via {@link normalizeSpec}.
 */
export interface MockResponseSpec {
  status?: number;
  /** JSON-serialized as the response body. Omit for an empty body. */
  body?: unknown;
  /** Raw response text. Useful when testing JSON integer precision. */
  rawBody?: string;
  /** Extra response headers (e.g. `{ "X-Request-ID": "abc" }`). */
  headers?: Record<string, string>;
  /** Reject the fetch with this value (network-error simulation). */
  throw?: unknown;
  /** Never resolve; reject only when the request signal aborts (timeout test). */
  hang?: boolean;
  /** Resolve after this many ms (fake-timer friendly; aborts win the race). */
  delayMs?: number;
}

/** Internal marker so we can distinguish a spec from a plain JSON body. */
const SPEC = Symbol("MockResponseSpec");
type TaggedSpec = MockResponseSpec & { [SPEC]?: true };

/** The controllable fetch double returned by {@link createMockFetch}. */
export interface MockFetch {
  /** Inject this into `new Client({ fetch })`. */
  readonly fetch: FetchLike;
  /** Every captured request, in call order. */
  readonly calls: CapturedRequest[];
  /** The most recent captured request (throws if none yet). */
  lastCall(): CapturedRequest;
  /** Register a routed response for a `(method, path)` pair. */
  on(method: string, path: string, spec: MockResponseSpec | unknown): MockFetch;
  /** Push one or more sequential responses, consumed FIFO across all calls. */
  queue(...specs: Array<MockResponseSpec | unknown>): MockFetch;
  /** Clear captured calls, queued responses, and routes. */
  reset(): void;
}

function isSpec(value: unknown): value is MockResponseSpec {
  if (typeof value !== "object" || value === null) return false;
  if ((value as TaggedSpec)[SPEC]) return true;
  // Heuristic: a plain object that ONLY carries spec keys is a spec.
  const keys = Object.keys(value as Record<string, unknown>);
  if (keys.length === 0) return false;
  const specKeys = new Set(["status", "body", "rawBody", "headers", "throw", "hang", "delayMs"]);
  return keys.every((k) => specKeys.has(k));
}

function normalizeSpec(input: MockResponseSpec | unknown): MockResponseSpec {
  return isSpec(input) ? input : { status: 200, body: input };
}

/** Explicitly tag an object as a spec (use when a JSON body looks like a spec). */
export function spec(s: MockResponseSpec): MockResponseSpec {
  return Object.assign({ [SPEC]: true } as TaggedSpec, s);
}

/** Convenience builders. */
export function json(
  body: unknown,
  status = 200,
  headers?: Record<string, string>,
): MockResponseSpec {
  return spec({ status, body, headers });
}
export function error(
  status: number,
  body: unknown,
  headers?: Record<string, string>,
): MockResponseSpec {
  return spec({ status, body, headers });
}

function buildResponse(s: MockResponseSpec): Response {
  const status = s.status ?? 200;
  const headers = new Headers(s.headers ?? {});
  if (!headers.has("content-type") && s.body !== undefined) {
    headers.set("content-type", "application/json");
  }
  const body =
    s.rawBody !== undefined ? s.rawBody : s.body === undefined ? null : JSON.stringify(s.body);
  return new Response(body, { status, headers });
}

function abortError(signal: AbortSignal): unknown {
  const reason = (signal as AbortSignal & { reason?: unknown }).reason;
  if (reason !== undefined) return reason;
  return new DOMException("The operation was aborted.", "AbortError");
}

/**
 * Build a controllable `fetch` double.
 *
 * Resolution order per call: queued responses (FIFO) take precedence; otherwise
 * a route registered via {@link MockFetch.on} matching `(method, path)` is used;
 * otherwise the fetch rejects with a descriptive error.
 *
 * Every call is recorded in {@link MockFetch.calls} BEFORE the response is
 * produced, including aborted calls, so header/body/retry assertions are exact.
 */
export function createMockFetch(): MockFetch {
  const calls: CapturedRequest[] = [];
  const sequential: MockResponseSpec[] = [];
  const routes = new Map<string, MockResponseSpec>();

  const routeKey = (method: string, path: string) => `${method.toUpperCase()} ${path}`;

  const fetchImpl: FetchLike = (input, init = {} as RequestInit) => {
    const url = String(input);
    let path = url;
    let query = "";
    try {
      const parsedUrl = new URL(url);
      path = parsedUrl.pathname;
      query = parsedUrl.search.slice(1);
    } catch {
      // relative or odd URL - keep as-is
    }
    const method = (init.method ?? "GET").toUpperCase();

    const headerRecord: Record<string, string> = {};
    new Headers(init.headers as HeadersInit | undefined).forEach((v, k) => {
      headerRecord[k] = v;
    });

    const rawBody = typeof init.body === "string" ? init.body : undefined;
    let parsed: unknown;
    if (rawBody !== undefined) {
      try {
        parsed = JSON.parse(rawBody);
      } catch {
        parsed = undefined;
      }
    }

    calls.push({ url, path, query, method, headers: headerRecord, rawBody, body: parsed });

    const signal = init.signal ?? undefined;

    // Resolve which spec applies.
    let chosen: MockResponseSpec | undefined = sequential.shift();
    if (!chosen) chosen = routes.get(routeKey(method, path));
    if (!chosen) {
      return Promise.reject(new Error(`mockFetch: no response registered for ${method} ${path}`));
    }
    const resSpec = chosen;

    // A pre-aborted signal short-circuits everything.
    if (signal?.aborted) {
      return Promise.reject(abortError(signal));
    }

    if (resSpec.throw !== undefined) {
      return Promise.reject(resSpec.throw);
    }

    if (resSpec.hang) {
      return new Promise<Response>((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(abortError(signal)), { once: true });
      });
    }

    if (resSpec.delayMs && resSpec.delayMs > 0) {
      return new Promise<Response>((resolve, reject) => {
        const timer = setTimeout(() => resolve(buildResponse(resSpec)), resSpec.delayMs);
        signal?.addEventListener(
          "abort",
          () => {
            clearTimeout(timer);
            reject(abortError(signal));
          },
          { once: true },
        );
      });
    }

    return Promise.resolve(buildResponse(resSpec));
  };

  const api: MockFetch = {
    fetch: fetchImpl,
    calls,
    lastCall() {
      const c = calls[calls.length - 1];
      if (!c) throw new Error("mockFetch: no calls captured yet");
      return c;
    },
    on(method, path, s) {
      routes.set(routeKey(method, path), normalizeSpec(s));
      return api;
    },
    queue(...specs) {
      for (const s of specs) sequential.push(normalizeSpec(s));
      return api;
    },
    reset() {
      calls.length = 0;
      sequential.length = 0;
      routes.clear();
    },
  };

  return api;
}
