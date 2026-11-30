/**
 * Item-list chunking and the merge of chunked responses (conformance rules R6
 * to R13).
 *
 * A POST with an item list sends at most `chunking.size` (100) items per
 * request, counted after trimming and deduping. Longer lists go out as
 * sequential requests, one after the previous settled, and the responses are
 * merged in chunk-index order. An all-invalid 400 or all-missing 404 on one
 * chunk folds into the merged `errors[]` so its good siblings survive; any
 * other failure stops the batch and is raised with the merge so far attached
 * as `partial`.
 */

import { Cs2shError, UsageError } from "./errors.js";
import { RUNTIME } from "./generated/spec.js";
import type { ItemError } from "./generated/types.js";
import type { CallOptions, RequestSpec, Transport } from "./http.js";
import { type WithMeta, attachMeta, metaOf } from "./meta.js";
import type { ChunkingSpec } from "./operation.js";

/**
 * Leading or trailing Unicode White_Space, the set Go's `strings.TrimSpace`
 * (the server) trims (R6). `String.prototype.trim` would also strip U+FEFF and
 * keep U+0085.
 */
const EDGE_WHITE_SPACE =
  /^[\t\n\v\f\r \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\t\n\v\f\r \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/g;

/** Trim each item, drop empties and non-strings, dedupe keeping first-seen order (R6). */
export function normalizeItems(items: readonly unknown[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of items) {
    if (typeof raw !== "string") {
      continue;
    }
    const trimmed = raw.replace(EDGE_WHITE_SPACE, "");
    if (trimmed === "" || seen.has(trimmed)) {
      continue;
    }
    seen.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

/** {@link normalizeItems}, then split into groups of at most `size` (R7). */
export function chunkItems(
  items: readonly unknown[],
  size: number = RUNTIME.chunkSize,
): string[][] {
  const normalized = normalizeItems(items);
  const chunks: string[][] = [];
  for (let i = 0; i < normalized.length; i += size) {
    chunks.push(normalized.slice(i, i + size));
  }
  return chunks;
}

type Json = Record<string, unknown>;

function isRecord(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `details.errors` when it is a non-empty array. */
function detailErrors(err: Cs2shError): unknown[] | undefined {
  const errors = isRecord(err.details) ? err.details.errors : undefined;
  return Array.isArray(errors) && errors.length > 0 ? errors : undefined;
}

/**
 * R11: a 400 `validation_error` or a 404 `not_found` folds when it carries
 * per-item `details.errors` or its message says every item failed.
 */
function isFoldable(err: unknown): err is Cs2shError {
  if (!(err instanceof Cs2shError)) {
    return false;
  }
  const fold = RUNTIME.fold;
  let marker: string;
  if (err.status === fold.validationStatus && err.code === fold.validationError) {
    marker = fold.validationMessageMarker;
  } else if (err.status === fold.notFoundStatus && err.code === fold.notFoundError) {
    marker = fold.notFoundMessageMarker;
  } else {
    return false;
  }
  return detailErrors(err) !== undefined || err.message.includes(marker);
}

/** A folded chunk's per-item errors: `details.errors`, else one per item of the chunk. */
function foldedErrors(err: Cs2shError, chunk: string[], chunking: ChunkingSpec): ItemError[] {
  const detailed = detailErrors(err);
  if (detailed !== undefined) {
    return detailed as ItemError[];
  }
  const code =
    err.status === RUNTIME.fold.validationStatus ? chunking.invalidCode : chunking.missingCode;
  return chunk.map((item) => ({ item, code, message: err.message }));
}

/** A series counts as empty when missing, null, `[]` or `{}`. */
function isEmptySeries(value: unknown): boolean {
  if (value === undefined || value === null) return true;
  if (Array.isArray(value)) return value.length === 0;
  return isRecord(value) && Object.keys(value).length === 0;
}

function variantsOf(entry: Json): Json {
  return isRecord(entry.variants) ? entry.variants : {};
}

/**
 * R10: when the earlier entry's base series is empty (a phase-only chunk),
 * its fields other than `variants` give way to the later entry's. Then the
 * `variants` maps are unioned, the earlier entry winning a shared key.
 */
function mergeVariants(prev: unknown, next: unknown, baseField: string): unknown {
  if (!isRecord(prev) || !isRecord(next)) {
    return next;
  }
  const base = isEmptySeries(prev[baseField]) ? next : prev;
  const out: Json = {};
  for (const [key, value] of Object.entries(base)) {
    if (key !== "variants") out[key] = value;
  }
  const variants: Json = { ...variantsOf(prev) };
  for (const [key, value] of Object.entries(variantsOf(next))) {
    if (!Object.prototype.hasOwnProperty.call(variants, key)) variants[key] = value;
  }
  if (Object.keys(variants).length > 0 || "variants" in prev || "variants" in next) {
    out.variants = variants;
  }
  return out;
}

type Outcome = { part: WithMeta<Json> } | { folded: Cs2shError };

/**
 * R8, R13: top-level fields from the first successful chunk, `items` merged
 * (R9 or R10), `errors` concatenated in chunk order (left out when empty), and
 * the meta of the last chunk that returned 2xx.
 */
function merge(
  outcomes: readonly Outcome[],
  chunks: string[][],
  chunking: ChunkingSpec,
): WithMeta<Json> | undefined {
  let envelope: Json | undefined;
  let last: Json | undefined;
  const items: Json = {};
  const errors: unknown[] = [];
  outcomes.forEach((outcome, i) => {
    if ("folded" in outcome) {
      errors.push(...foldedErrors(outcome.folded, chunks[i], chunking));
      return;
    }
    const part = outcome.part;
    envelope ??= part;
    last = part;
    for (const [key, entry] of Object.entries(isRecord(part.items) ? part.items : {})) {
      const seen = Object.prototype.hasOwnProperty.call(items, key);
      items[key] =
        seen && chunking.merge === "variants"
          ? mergeVariants(items[key], entry, chunking.baseSeriesField ?? "data")
          : entry;
    }
    if (Array.isArray(part.errors)) {
      errors.push(...part.errors);
    }
  });
  if (envelope === undefined) {
    return undefined;
  }
  const out: Json = {};
  for (const [key, value] of Object.entries(envelope)) {
    if (key !== chunking.itemsField && key !== "items" && key !== "errors") out[key] = value;
  }
  out.items = items;
  if (errors.length > 0) {
    out.errors = errors;
  }
  const meta = metaOf(last);
  return (meta === undefined ? out : attachMeta(out, meta)) as WithMeta<Json>;
}

/**
 * Send a chunked POST. `body` holds the set parameters including the raw
 * item list under `chunking.itemsField`; every chunk carries the other fields
 * unchanged.
 */
export async function postChunked<R>(
  transport: Transport,
  request: Omit<RequestSpec, "body">,
  body: Json,
  chunking: ChunkingSpec,
  opts: CallOptions | undefined,
): Promise<WithMeta<R>> {
  const raw = body[chunking.itemsField];
  const chunks = chunkItems(Array.isArray(raw) ? raw : [], chunking.size);
  if (chunks.length === 0) {
    throw new UsageError(
      `${chunking.itemsField} must hold at least one non-empty market_hash_name`,
    );
  }
  const send = (chunk: string[]) =>
    transport.request<Json>({ ...request, body: { ...body, [chunking.itemsField]: chunk } }, opts);

  // One chunk: its response or error is the call's (R12 covers a lone fold).
  if (chunks.length === 1) {
    return (await send(chunks[0])) as unknown as WithMeta<R>;
  }

  const outcomes: Outcome[] = [];
  for (const chunk of chunks) {
    try {
      outcomes.push({ part: await send(chunk) });
    } catch (err) {
      if (isFoldable(err)) {
        outcomes.push({ folded: err });
        continue;
      }
      // R12: stop; attach the merge so far when a chunk succeeded. A caller's
      // abort reason is not an SDK error and carries nothing.
      if (err instanceof Cs2shError) {
        err.partial = merge(outcomes, chunks, chunking);
      }
      throw err;
    }
  }
  const merged = merge(outcomes, chunks, chunking);
  if (merged === undefined) {
    // R12: nothing succeeded, so the first folded error is the call's.
    const first = outcomes[0] as { folded: Cs2shError };
    throw first.folded;
  }
  return merged as unknown as WithMeta<R>;
}
