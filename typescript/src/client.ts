import { ClientBase } from "./generated/api.js";
import { RUNTIME } from "./generated/spec.js";
import { MAX_TIMER_MS, Transport, checkTimeoutMs, defaultSleep } from "./http.js";
import type { Clock, FetchLike, ResolvedConfig, Sleeper } from "./http.js";
import { Runtime } from "./runtime.js";

/** Environment variable read when `apiKey` is not passed. */
export const API_KEY_ENV = RUNTIME.apiKeyEnv;

export interface ClientConfig {
  /**
   * API key. Defaults to the `CS2SH_API_KEY` environment variable where the
   * runtime has one; an empty string counts as unset. Only `health()` works
   * without a key: any other call rejects with a UsageError before sending.
   */
  apiKey?: string;
  /** Defaults to `https://api.cs2.sh`. */
  baseUrl?: string;
  /**
   * Retries after the first attempt, on network errors, timeouts, and HTTP
   * 408, 429, 500, 502, 503, 504. Defaults to `2` (three attempts).
   */
  maxRetries?: number;
  /** Per-attempt timeout in ms, through the body read. Defaults to `30000`. */
  timeoutMs?: number;
  /**
   * Longest `Retry-After` the client waits out, in ms. A longer one fails the
   * call at once with the error's `retryAfter` set. Defaults to `60000`.
   */
  maxRetryAfterMs?: number;
  /** Max physical sends per second, including retries. Default off. */
  requestsPerSecond?: number;
  fetch?: FetchLike;
  /**
   * Replaces the timer behind every retry and pacing wait. Tests and
   * conformance runners pass one to record delays without waiting.
   */
  sleep?: Sleeper;
  /** Replaces `Date.now` for `Retry-After` HTTP-dates and pacing. */
  now?: Clock;
}

/** `CS2SH_API_KEY` from `process.env`, where the runtime has one. */
function envApiKey(): string | undefined {
  const env = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process
    ?.env;
  return env?.[API_KEY_ENV];
}

function nonNegativeInteger(name: string, value: number): number {
  if (!Number.isInteger(value) || value < 0) {
    throw new RangeError(`${name} must be a non-negative integer`);
  }
  return value;
}

function resolveConfig(config: ClientConfig): ResolvedConfig {
  const baseUrl = (config.baseUrl?.trim() || RUNTIME.baseUrl).replace(/\/+$/, "");

  const maxRetries = nonNegativeInteger("maxRetries", config.maxRetries ?? RUNTIME.maxRetries);
  const timeoutMs = checkTimeoutMs("timeoutMs", config.timeoutMs ?? RUNTIME.timeoutSeconds * 1_000);
  const maxRetryAfterMs = config.maxRetryAfterMs ?? RUNTIME.retryAfterCapSeconds * 1_000;
  if (!(maxRetryAfterMs >= 0 && maxRetryAfterMs <= MAX_TIMER_MS)) {
    throw new RangeError(`maxRetryAfterMs must be between 0 and ${MAX_TIMER_MS}`);
  }

  const rawRps = config.requestsPerSecond ?? 0;
  const requestsPerSecond = Number.isFinite(rawRps) && rawRps > 0 ? rawRps : 0;

  const fetchImpl =
    config.fetch ??
    (typeof globalThis.fetch === "function"
      ? (globalThis.fetch.bind(globalThis) as FetchLike)
      : undefined);

  if (!fetchImpl) {
    throw new TypeError(
      "No fetch implementation available. This runtime has no global fetch; " +
        "pass a `fetch` in the client config (e.g. import { fetch } from 'undici' on Node < 18).",
    );
  }

  return {
    // R2: the explicit key, else the environment; an empty string is unset.
    apiKey: config.apiKey || envApiKey() || "",
    baseUrl,
    timeoutMs,
    maxRetries,
    maxRetryAfterMs,
    requestsPerSecond,
    fetch: fetchImpl,
    sleep: config.sleep ?? defaultSleep,
    now: config.now ?? Date.now,
  };
}

/**
 * cs2.sh API client. The namespaces and endpoint methods come from the
 * generated layer (`generated/api.ts`): `prices`, `market.{buff,steam,csfloat}`,
 * `archive`, `liquidity`, `sales`, `live`, plus `schema()`, `fx()`, `health()`
 * and `account()`.
 */
export class Client extends ClientBase {
  constructor(config: ClientConfig = {}) {
    super(new Runtime(new Transport(resolveConfig(config))));
  }
}
