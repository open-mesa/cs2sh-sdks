/**
 * The engine behind every generated endpoint method: turns an
 * {@link OperationSpec} and a params object into requests (R3 to R5, R25,
 * R26), and runs chunking, pagination (R24) and `live.follow` (R27). It knows
 * no endpoint by name; everything endpoint-specific is in the generated table.
 */

import { postChunked } from "./chunk.js";
import { UsageError } from "./errors.js";
import { LIVE_FOLLOW, OPERATIONS } from "./generated/spec.js";
import type { CallOptions, QueryParams, RequestSpec, Transport } from "./http.js";
import type { WithMeta } from "./meta.js";
import type { OperationSpec } from "./operation.js";

/** A method's arguments: `params` is optional when the params type has no required field. */
export type ParamsArgs<P> = {} extends P
  ? [params?: P, opts?: CallOptions]
  : [params: P, opts?: CallOptions];

/** A paginated operation: call it for one page, or `.pages()` for every page, lazily. */
export interface Paged<P, R> {
  (...args: ParamsArgs<P>): Promise<WithMeta<R>>;
  /**
   * Every page in order, following `page.next_cursor` with `{cursor}` alone.
   * Lazy: a page is requested only when the loop asks for it, with no wait
   * between pages.
   */
  pages(...args: ParamsArgs<P>): AsyncIterable<WithMeta<R>>;
}

/** A paginated operation whose pages carry rows: `.iter()` yields them one at a time. */
export interface PagedRows<P, R, Row> extends Paged<P, R> {
  /** Every row of every page in order; pages are fetched lazily as rows are consumed. */
  iter(...args: ParamsArgs<P>): AsyncIterable<Row>;
}

/** A ready-made live request: `body` POSTed to `path`. */
export interface FollowQuery {
  path: string;
  body: Record<string, unknown>;
}

const RESPONSE_TYPE = Symbol.for("@cs2sh/client.responseType");

/** The IR response type name a client call tagged its result with, if any. */
export function responseTypeOf(value: unknown): string | undefined {
  if (typeof value !== "object" || value === null) {
    return undefined;
  }
  const tag = (value as { [RESPONSE_TYPE]?: unknown })[RESPONSE_TYPE];
  return typeof tag === "string" ? tag : undefined;
}

/** Tag a parsed response with its IR type name, non-enumerably, for toRows(). */
function tag<T>(value: T, type: string): T {
  if (typeof value === "object" && value !== null) {
    Object.defineProperty(value, RESPONSE_TYPE, {
      value: type,
      enumerable: false,
      configurable: true,
    });
  }
  return value;
}

/** R3: set parameters only; `undefined`, `null` and an empty list count as unset. */
function setFields(params: object | undefined): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (params === undefined || params === null) {
    return out;
  }
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || (Array.isArray(value) && value.length === 0)) {
      continue;
    }
    out[key] = value;
  }
  return out;
}

function valueAt(root: unknown, path: readonly string[]): unknown {
  let current = root;
  for (const key of path) {
    if (typeof current !== "object" || current === null) {
      return undefined;
    }
    current = (current as Record<string, unknown>)[key];
  }
  return current;
}

export class Runtime {
  constructor(private readonly transport: Transport) {}

  /** The request for one call of `op`, without chunking. */
  private request(op: OperationSpec, params: object | undefined): RequestSpec {
    const base = {
      method: op.method,
      path: op.path,
      auth: op.auth,
      largeIntegers: op.largeIntegers,
    };
    const fields = setFields(params);
    if (op.method === "GET") {
      // R4: only declared keys; a csv key joins its list into one value.
      const query: QueryParams = {};
      for (const [key, encoding] of Object.entries(op.query ?? {})) {
        const value = fields[key];
        if (value !== undefined) {
          query[key] = encoding === "csv" && Array.isArray(value) ? value.join(",") : String(value);
        }
      }
      return { ...base, query };
    }
    const cursorField = op.pagination?.cursorField;
    if (cursorField !== undefined && fields[cursorField] !== undefined) {
      // R25: a cursor goes alone; the server rejects it with any other field.
      return { ...base, body: { [cursorField]: fields[cursorField] } };
    }
    return { ...base, body: { ...fields, ...op.constants } };
  }

  /** One call of `op`; chunked operations send and merge as many requests as the items need. */
  async call<R>(
    op: OperationSpec,
    params: object | undefined,
    opts?: CallOptions,
  ): Promise<WithMeta<R>> {
    const request = this.request(op, params);
    if (op.chunking !== undefined && request.body !== undefined) {
      const { body, ...rest } = request;
      try {
        const merged = await postChunked<R>(
          this.transport,
          rest,
          body as Record<string, unknown>,
          op.chunking,
          opts,
        );
        return tag(merged, op.response);
      } catch (err) {
        const partial = (err as { partial?: unknown }).partial;
        if (partial !== undefined) tag(partial, op.response);
        throw err;
      }
    }
    return tag(await this.transport.request<R>(request, opts), op.response);
  }

  /** Pages of `op` (R24): the first call, then `{cursor}` alone while `next_cursor` is set. */
  async *pages<R>(
    op: OperationSpec,
    params: object | undefined,
    opts?: CallOptions,
  ): AsyncGenerator<WithMeta<R>, void, undefined> {
    const pagination = op.pagination;
    if (pagination === undefined) {
      throw new UsageError(`${op.id} does not paginate`);
    }
    let page = await this.call<R>(op, params, opts);
    yield page;
    for (;;) {
      const next = valueAt(page, pagination.nextCursorPath);
      if (next === undefined || next === null) {
        return;
      }
      page = await this.call<R>(op, { [pagination.cursorField]: next }, opts);
      yield page;
    }
  }

  /** Rows of every page of `op`, in order (R24). */
  async *rows<Row>(
    op: OperationSpec,
    params: object | undefined,
    opts?: CallOptions,
  ): AsyncGenerator<Row, void, undefined> {
    const rowsPath = op.pagination?.rowsPath;
    if (!rowsPath) {
      throw new UsageError(`${op.id} has no rows to iterate; use pages()`);
    }
    for await (const page of this.pages<unknown>(op, params, opts)) {
      const rows = valueAt(page, rowsPath);
      if (Array.isArray(rows)) {
        yield* rows as Row[];
      }
    }
  }

  /** A callable for a paginated operation, with `.pages()`. */
  paged<P, R>(op: OperationSpec): Paged<P, R> {
    const method = ((params?: P, opts?: CallOptions) =>
      this.call<R>(op, params as object | undefined, opts)) as unknown as Paged<P, R>;
    method.pages = ((params?: P, opts?: CallOptions) =>
      this.pages<R>(op, params as object | undefined, opts)) as Paged<P, R>["pages"];
    return method;
  }

  /** A callable for a paginated operation with rows, with `.pages()` and `.iter()`. */
  pagedRows<P, R, Row>(op: OperationSpec): PagedRows<P, R, Row> {
    const method = this.paged<P, R>(op) as PagedRows<P, R, Row>;
    method.iter = ((params?: P, opts?: CallOptions) =>
      this.rows<Row>(op, params as object | undefined, opts)) as PagedRows<P, R, Row>["iter"];
    return method;
  }

  /**
   * R27: POST a ready-made live query. A data path is sent as its structured
   * operation (`raw_response:false` added; a `cursor` goes alone); an
   * `/options` path sends the body unchanged. Any other path is a usage error.
   */
  async follow<R>(query: FollowQuery, opts?: CallOptions): Promise<WithMeta<R>> {
    const path = query?.path;
    const id =
      typeof path === "string" && Object.prototype.hasOwnProperty.call(LIVE_FOLLOW, path)
        ? LIVE_FOLLOW[path]
        : undefined;
    if (id === undefined) {
      throw new UsageError(
        `live.follow needs a live data or /options path, got ${JSON.stringify(query?.path)}`,
      );
    }
    const body = query.body;
    if (typeof body !== "object" || body === null || Array.isArray(body)) {
      throw new UsageError("live.follow needs a body object");
    }
    const op: OperationSpec = OPERATIONS[id];
    if (op.constants === undefined) {
      return tag(
        await this.transport.request<R>(
          { method: op.method, path: op.path, auth: op.auth, body },
          opts,
        ),
        op.response,
      );
    }
    const cursorField = op.pagination?.cursorField ?? "cursor";
    const sent =
      body[cursorField] !== undefined && body[cursorField] !== null
        ? { [cursorField]: body[cursorField] }
        : { ...body, ...op.constants };
    return tag(
      await this.transport.request<R>(
        { method: op.method, path: op.path, auth: op.auth, body: sent },
        opts,
      ),
      op.response,
    );
  }
}
