/**
 * Response metadata: what the HTTP exchange said about a response, kept apart
 * from the parsed JSON body.
 *
 * The transport attaches a {@link ResponseMeta} to every parsed response as a
 * NON-enumerable `meta` property, so it never shows up in `JSON.stringify`,
 * object spread, `Object.keys`, or deep-equality checks, and a response
 * round-trips to JSON exactly as the server sent it. {@link WithMeta} is the
 * type the transport returns, so any response type gets `meta` without
 * per-type code.
 */

import { RUNTIME } from "./generated/spec.js";

/** Rate-limit headers. The server sends them on live routes only today. */
export interface RateLimitInfo {
  /** `X-RateLimit-Limit`: allowed requests per minute; can be fractional (`0.5`). */
  limit?: number;
  /** `X-RateLimit-Remaining`: requests available now. */
  remaining?: number;
  /** `X-RateLimit-Reset`: seconds until the allowance is full again. */
  reset?: number;
  /** `X-Live-Demo-Limit`: a demo key's lifetime live-call allowance. */
  demoLimit?: number;
  /** `X-Live-Demo-Remaining`: live calls left on a demo key. */
  demoRemaining?: number;
}

export interface ResponseMeta {
  /** HTTP status of the response. */
  status: number;
  /** `X-Request-ID`; quote it when reporting a problem. */
  requestId?: string;
  /** Present only when the response carried at least one rate-limit header. */
  rateLimit?: RateLimitInfo;
}

/** A parsed response body plus its non-enumerable {@link ResponseMeta}. */
export type WithMeta<T> = T & { readonly meta: ResponseMeta };

const HEADERS = RUNTIME.metaHeaders;
/** A whole number, or (`X-RateLimit-Limit` only) a decimal one. */
const INTEGER = /^\d+$/;
const DECIMAL = /^\d+(\.\d+)?$/;
const RATE_LIMIT_HEADERS: ReadonlyArray<[keyof RateLimitInfo, string, RegExp]> = [
  ["limit", HEADERS.rateLimitLimit, DECIMAL],
  ["remaining", HEADERS.rateLimitRemaining, INTEGER],
  ["reset", HEADERS.rateLimitReset, INTEGER],
  ["demoLimit", HEADERS.liveDemoLimit, INTEGER],
  ["demoRemaining", HEADERS.liveDemoRemaining, INTEGER],
];

/** The `X-Request-ID` header, or `undefined` when absent or empty. */
export function requestIdFrom(headers: Headers | undefined): string | undefined {
  const value = headers?.get(HEADERS.requestId)?.trim();
  return value ? value : undefined;
}

/** Build the metadata for one HTTP response from its status and headers. */
export function metaFrom(status: number, headers: Headers | undefined): ResponseMeta {
  const meta: ResponseMeta = { status };
  const requestId = requestIdFrom(headers);
  if (requestId !== undefined) {
    meta.requestId = requestId;
  }
  const rateLimit: RateLimitInfo = {};
  let any = false;
  for (const [key, header, form] of RATE_LIMIT_HEADERS) {
    const raw = headers?.get(header)?.trim();
    // A missing or malformed header is left out.
    if (raw !== undefined && form.test(raw)) {
      rateLimit[key] = Number(raw);
      any = true;
    }
  }
  if (any) {
    meta.rateLimit = rateLimit;
  }
  return meta;
}

/** Attach `meta` to `target` as a non-enumerable, read-only property. */
export function attachMeta<T extends object>(target: T, meta: ResponseMeta): WithMeta<T> {
  Object.defineProperty(target, "meta", {
    value: meta,
    enumerable: false,
    writable: false,
    configurable: true,
  });
  return target as WithMeta<T>;
}

/** The `meta` a response carries, or `undefined` for a plain object. */
export function metaOf(value: unknown): ResponseMeta | undefined {
  if (typeof value !== "object" || value === null) {
    return undefined;
  }
  return (value as { meta?: ResponseMeta }).meta;
}
