/**
 * `@cs2sh/client` - official TypeScript / JavaScript / Node SDK for the cs2.sh
 * public CS2 skin-pricing data API.
 *
 * Public entrypoint: re-exports the full surface. Consumers import from the
 * package root, e.g. `import { Client, bestAsk } from "@cs2sh/client"`.
 */

export { Client } from "./client.js";
export type { ClientConfig } from "./client.js";
export type { CallOptions, Clock, FetchLike, Sleeper } from "./http.js";
export type { RateLimitInfo, ResponseMeta, WithMeta } from "./meta.js";
export type { FollowQuery, Paged, PagedRows, ParamsArgs } from "./runtime.js";

export {
  AuthenticationError,
  Cs2shError,
  NotFoundError,
  PermissionDeniedError,
  RateLimitError,
  ServerError,
  TransportError,
  UsageError,
  ValidationError,
} from "./errors.js";
export type { Cs2shErrorInit } from "./errors.js";

// Generated: wire models, request params and enums for every IR type, and the
// namespace classes behind client.prices, client.live, ...
export type * from "./generated/types.js";
export * from "./generated/api.js";

// Best ask and bid, variant lookup.
export * from "./helpers.js";

// Rows and CSV from the generated rows table (R29 to R31).
export { toRows } from "./rows.js";
export type { Row, Scalar } from "./rows.js";
export { rowsToCsv, toCsv } from "./csv.js";

// Steam orderbook depth math (mid, spread, depth sums, ladder walks).
export * from "./orderbook.js";
