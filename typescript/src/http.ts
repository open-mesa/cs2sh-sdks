import { type Cs2shError, TransportError, UsageError, mapHttpError } from "./errors.js";
import { RUNTIME } from "./generated/spec.js";
import { parseJson } from "./json.js";
import { type WithMeta, attachMeta, metaFrom, requestIdFrom } from "./meta.js";

/** Fetch subset used by the transport. */
export type FetchLike = (input: string, init: RequestInit) => Promise<Response>;

/**
 * Waits `ms` milliseconds. Every wait the transport makes (retry delays and
 * `requestsPerSecond` pacing) goes through the client's sleeper, so a test or
 * conformance runner can record each delay and skip the real wait by passing
 * `sleep` in the client config. It should reject with `signal.reason` once
 * `signal` aborts; the transport re-checks the caller's signal after every
 * wait, so a sleeper that ignores it only delays the abort.
 */
export type Sleeper = (ms: number, signal: AbortSignal) => Promise<void>;

/** The current time in ms since the epoch. Replaceable for tests (`Retry-After` dates, pacing). */
export type Clock = () => number;

export interface CallOptions {
  /**
   * Aborts the call, including pending retries, remaining chunks and the next
   * page. The call rejects with `signal.reason`. For an overall deadline
   * across retries, pass `AbortSignal.timeout(ms)`.
   */
  signal?: AbortSignal;
  /** Per-attempt timeout for this call in ms, overriding the client's `timeoutMs`. */
  timeoutMs?: number;
}

/** GET query parameters, already encoded to strings. */
export type QueryParams = Record<string, string>;

export interface ResolvedConfig {
  apiKey: string;
  baseUrl: string;
  timeoutMs: number;
  maxRetries: number;
  maxRetryAfterMs: number;
  requestsPerSecond: number;
  fetch: FetchLike;
  sleep: Sleeper;
  now: Clock;
}

/** One logical request. */
export interface RequestSpec {
  method: "GET" | "POST";
  path: string;
  query?: QueryParams;
  body?: unknown;
  /** `false` sends no Authorization header and needs no key (only `/health`). */
  auth: boolean;
  /** Response paths of integers to keep as decimal text (`OperationSpec.largeIntegers`). */
  largeIntegers?: readonly (readonly string[])[];
}

const RETRY_STATUSES: ReadonlySet<number> = new Set(RUNTIME.retryStatuses);
const RETRY_BASE_MS = RUNTIME.backoff.baseSeconds * 1_000;
const RETRY_CAP_MS = RUNTIME.backoff.capSeconds * 1_000;
/** Largest delay `setTimeout` honors; anything above fires immediately. */
export const MAX_TIMER_MS = 2_147_483_647;

export class Transport {
  private readonly config: ResolvedConfig;
  private paceGate: Promise<void> = Promise.resolve();
  private nextSendAt = 0;

  constructor(config: ResolvedConfig) {
    this.config = config;
  }

  /** Optional min-interval gate for physical sends. */
  private pace(signal: AbortSignal): Promise<void> {
    const rps = this.config.requestsPerSecond;
    if (rps <= 0) {
      return Promise.resolve();
    }
    const interval = 1_000 / rps;
    const prior = this.paceGate;
    let release!: () => void;
    this.paceGate = new Promise<void>((resolve) => {
      release = resolve;
    });
    return (async () => {
      try {
        await prior;
        const wait = this.nextSendAt - this.config.now();
        if (wait > 0) {
          await this.config.sleep(wait, signal);
        }
        this.nextSendAt = Math.max(this.config.now(), this.nextSendAt) + interval;
      } finally {
        release();
      }
    })();
  }

  /**
   * One logical request: up to `maxRetries + 1` attempts. Network failures
   * (before or while reading the body), per-attempt timeouts, and the retry
   * statuses are retried after the response's `Retry-After` when present,
   * else a full-jitter exponential backoff. A `Retry-After` above
   * `maxRetryAfterMs` is not waited out: the error is thrown at once with
   * `retryAfter` set. A 2xx body that fails to decompress or is not a JSON
   * object is a {@link TransportError} and is not retried.
   */
  async request<T>(spec: RequestSpec, opts: CallOptions | undefined): Promise<WithMeta<T>> {
    const { method, path, query, body, auth } = spec;
    const { apiKey, baseUrl, maxRetries, maxRetryAfterMs, fetch: doFetch, sleep } = this.config;
    const timeoutMs =
      opts?.timeoutMs === undefined
        ? this.config.timeoutMs
        : checkTimeoutMs("timeoutMs", opts.timeoutMs);

    if (auth && apiKey === "") {
      throw new UsageError(
        `an API key is required for ${method} ${path}: pass apiKey or set ${RUNTIME.apiKeyEnv}`,
      );
    }

    const url = baseUrl + path + queryString(query);
    const headers: Record<string, string> = {
      Accept: "application/json",
      "Accept-Encoding": RUNTIME.acceptEncoding,
    };
    if (auth) {
      headers[RUNTIME.authHeader] = `${RUNTIME.authScheme} ${apiKey}`;
    }
    const init: RequestInit = { method, headers };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }

    const callerSignal = opts?.signal;
    // Retry and pacing waits end early only when the caller aborts.
    const waitSignal = callerSignal ?? new AbortController().signal;

    let delayMs = 0;
    for (let attempt = 0; ; attempt++) {
      if (attempt > 0) {
        await sleep(delayMs, waitSignal);
      }
      await this.pace(waitSignal);
      if (callerSignal?.aborted) {
        throw callerSignal.reason;
      }
      const retriesLeft = attempt < maxRetries;

      // One controller per attempt carries both the timeout and the caller's
      // abort, and stays armed through the body read.
      const controller = new AbortController();
      let timedOut = false;
      const timer = setTimeout(() => {
        timedOut = true;
        controller.abort(new DOMException("Request timed out", "TimeoutError"));
      }, timeoutMs);
      const forwardAbort = () => controller.abort(callerSignal?.reason);
      callerSignal?.addEventListener("abort", forwardAbort, { once: true });

      let res: Response | undefined;
      try {
        res = await doFetch(url, { ...init, signal: controller.signal });
        if (res.ok) {
          const text = await readBody(res);
          return parseSuccess<T>(res, text, spec.largeIntegers);
        }
        const retryAfter = parseRetryAfter(res.headers.get("retry-after"), this.config.now());
        const waitable = retryAfter === undefined || retryAfter * 1_000 <= maxRetryAfterMs;
        if (RETRY_STATUSES.has(res.status) && retriesLeft && waitable) {
          // Release the unread body so its connection is not held until GC.
          void res.body?.cancel().catch(() => {});
          delayMs = retryAfter === undefined ? backoffMs(attempt) : retryAfter * 1_000;
          continue;
        }
        throw await toHttpError(res, retryAfter);
      } catch (err) {
        if (callerSignal?.aborted) {
          throw callerSignal.reason;
        }
        if (timedOut) {
          if (retriesLeft) {
            delayMs = backoffMs(attempt);
            continue;
          }
          throw new TransportError("request timed out", {
            cause: err instanceof TransportError ? err.cause : err,
            status: res?.status,
            requestId: requestIdFrom(res?.headers),
          });
        }
        if (err instanceof BodyReadError) {
          if (retriesLeft) {
            delayMs = backoffMs(attempt);
            continue;
          }
          throw new TransportError("connection failed while reading the response body", {
            cause: err.reason,
            status: res?.status,
            requestId: requestIdFrom(res?.headers),
          });
        }
        if (res === undefined) {
          if (retriesLeft) {
            delayMs = backoffMs(attempt);
            continue;
          }
          throw new TransportError("network request failed", { cause: err });
        }
        throw err;
      } finally {
        clearTimeout(timer);
        callerSignal?.removeEventListener("abort", forwardAbort);
      }
    }
  }
}

/** Full jitter: uniform in `[0, min(cap, base * 2^retry))` for the 0-based `retry`. */
function backoffMs(retry: number): number {
  return Math.random() * Math.min(RETRY_CAP_MS, RETRY_BASE_MS * 2 ** retry);
}

/** A network failure while reading a body: retried like one before the response. */
class BodyReadError extends Error {
  readonly reason: unknown;
  constructor(reason: unknown) {
    super("body read failed");
    this.reason = reason;
  }
}

/** True when `err` or one of its causes is a zlib error (`Z_DATA_ERROR`, ...). */
function isDecompressionError(err: unknown): boolean {
  for (let cur = err, depth = 0; cur && depth < 8; depth++) {
    const code = (cur as { code?: unknown }).code;
    if (typeof code === "string" && code.startsWith("Z_")) {
      return true;
    }
    cur = (cur as { cause?: unknown }).cause;
  }
  return false;
}

/**
 * Read a 2xx body as text. A body that fails to decompress is a
 * {@link TransportError}; any other failure is a {@link BodyReadError}, which
 * the retry loop treats as a network failure.
 */
async function readBody(res: Response): Promise<string> {
  try {
    return await res.text();
  } catch (err) {
    if (isDecompressionError(err)) {
      throw new TransportError("response body failed to decompress", {
        cause: err,
        status: res.status,
        requestId: requestIdFrom(res.headers),
      });
    }
    throw new BodyReadError(err);
  }
}

function parseSuccess<T>(
  res: Response,
  text: string,
  largeIntegers: RequestSpec["largeIntegers"],
): WithMeta<T> {
  const context = { status: res.status, requestId: requestIdFrom(res.headers) };
  let body: unknown;
  try {
    body = parseJson(text, largeIntegers);
  } catch (err) {
    throw new TransportError("response body is not JSON", { ...context, cause: err });
  }
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new TransportError("response body is not a JSON object", context);
  }
  return attachMeta(body, metaFrom(res.status, res.headers)) as WithMeta<T>;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAY = "(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)";
const LONG_DAY = "(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)";
const MONTH = `(${MONTHS.join("|")})`;
const TIME = "(\\d{2}):(\\d{2}):(\\d{2})";
/** The three HTTP-date forms of RFC 9110 section 5.6.7. */
const IMF_FIXDATE = new RegExp(`^${DAY}, (\\d{2}) ${MONTH} (\\d{4}) ${TIME} GMT$`);
const RFC_850 = new RegExp(`^${LONG_DAY}, (\\d{2})-${MONTH}-(\\d{2}) ${TIME} GMT$`);
const ASCTIME = new RegExp(`^${DAY} ${MONTH} ( \\d|\\d{2}) ${TIME} (\\d{4})$`);

/** Parse an HTTP-date; `undefined` for anything else. */
function httpDate(raw: string, now: number): number | undefined {
  // Each form yields [day, month, year, hh, mm, ss].
  const imf = IMF_FIXDATE.exec(raw);
  const rfc850 = imf ? null : RFC_850.exec(raw);
  const asc = imf || rfc850 ? null : ASCTIME.exec(raw);
  let parts: string[];
  if (imf) {
    parts = imf.slice(1, 7);
  } else if (rfc850) {
    // A two-digit year more than 50 years ahead is read as the past century.
    let year = 2000 + Number(rfc850[3]);
    if (year > new Date(now).getUTCFullYear() + 50) year -= 100;
    parts = [rfc850[1], rfc850[2], String(year), rfc850[4], rfc850[5], rfc850[6]];
  } else if (asc) {
    parts = [asc[2], asc[1], asc[6], asc[3], asc[4], asc[5]];
  } else {
    return undefined;
  }
  const [day, month, year, hh, mm, ss] = parts;
  return Date.UTC(
    Number(year),
    MONTHS.indexOf(month),
    Number(day.trim()),
    Number(hh),
    Number(mm),
    Number(ss),
  );
}

/**
 * Parse a `Retry-After` value into whole seconds: delta-seconds (a
 * non-negative integer), or an HTTP-date measured from `now` and rounded up
 * (a past date is `0`). `undefined` when absent or anything else, decimals
 * included.
 */
export function parseRetryAfter(
  value: string | null | undefined,
  now: number = Date.now(),
): number | undefined {
  const raw = value?.trim();
  if (!raw) {
    return undefined;
  }
  if (/^\d+$/.test(raw)) {
    return Number(raw);
  }
  const at = httpDate(raw, now);
  return at === undefined ? undefined : Math.max(0, Math.ceil((at - now) / 1_000));
}

/** Validate a timeout in ms: finite, positive, and within the timer range. */
export function checkTimeoutMs(name: string, value: number): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0 || value > MAX_TIMER_MS) {
    throw new RangeError(`${name} must be a positive number of milliseconds up to ${MAX_TIMER_MS}`);
  }
  return value;
}

/** Encode `query` with keys sorted for a deterministic URL; `""` when empty. */
function queryString(query: QueryParams | undefined): string {
  if (query === undefined) {
    return "";
  }
  const params = new URLSearchParams();
  for (const key of Object.keys(query).sort()) {
    params.append(key, query[key]);
  }
  const encoded = params.toString();
  return encoded === "" ? "" : `?${encoded}`;
}

async function toHttpError(res: Response, retryAfter: number | undefined): Promise<Cs2shError> {
  let body: unknown;
  try {
    body = JSON.parse(await res.text());
  } catch {
    body = undefined;
  }
  return mapHttpError(res.status, body, { requestId: requestIdFrom(res.headers), retryAfter });
}

/** The default {@link Sleeper}: a timer that rejects with `signal.reason` on abort. */
export function defaultSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason);
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}
