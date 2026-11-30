/**
 * The shape of the generated tables (`generated/spec.ts`). Pure types: the
 * runtime reads an {@link OperationSpec} to send and parse a call and a
 * {@link RowsSpec} to flatten a response, so it never knows an endpoint by name.
 */

/** How the items of a chunked POST are split and the responses merged. */
export interface ChunkingSpec {
  readonly itemsField: string;
  readonly size: number;
  /** Per-item code synthesized for an all-missing 404 without `details.errors`. */
  readonly missingCode: string;
  /** Per-item code synthesized for an all-invalid 400 without `details.errors`. */
  readonly invalidCode: string;
  /** `overwrite`: a later chunk's entry replaces an earlier one. `variants`: R10. */
  readonly merge: "overwrite" | "variants";
  /** `variants` only: the series that is empty on a phase-only chunk's entry. */
  readonly baseSeriesField?: string;
}

/** How a paginated operation continues. */
export interface PaginationSpec {
  readonly cursorField: string;
  readonly nextCursorPath: readonly string[];
  /** Where `iter()` finds a page's rows; `null` means `pages()` only. */
  readonly rowsPath: readonly string[] | null;
  /** `cursor_only`: the next request carries the cursor alone. */
  readonly continuation: "cursor_only";
}

export interface OperationSpec {
  readonly id: string;
  readonly method: "GET" | "POST";
  readonly path: string;
  /** `false` only for `/health`: no Authorization header and no key needed. */
  readonly auth: boolean;
  /** IR name of the response type. */
  readonly response: string;
  readonly status: "public" | "unreleased";
  readonly paramsIn?: "query" | "body";
  /** GET only: every query key the operation accepts, with its encoding. */
  readonly query?: Readonly<Record<string, "plain" | "csv">>;
  /** Body fields the SDK always sends (structured live calls: `raw_response:false`). */
  readonly constants?: Readonly<Record<string, unknown>>;
  readonly chunking?: ChunkingSpec;
  readonly pagination?: PaginationSpec;
  /**
   * Paths in the response to integers that can exceed 2^53. `"*"` stands for
   * any map key or array index. Each such integer is kept as decimal text.
   */
  readonly largeIntegers?: readonly (readonly string[])[];
}

/**
 * One column of a rows table, in column order. `key` is the item key and
 * `variant` the variant key (`""` for the base entry); `response` reads
 * `path` in the response; `level` reads `path` in that level's object (level
 * 0 is the entry); `level_key` is the field name a `fields` level walked.
 */
export type RowsColumn =
  | { readonly from: "key" | "variant"; readonly name: string }
  | { readonly from: "response"; readonly name: string; readonly path: readonly string[] }
  | {
      readonly from: "level";
      readonly level: number;
      readonly name: string;
      readonly path: readonly string[];
    }
  | { readonly from: "level_key"; readonly level: number; readonly name: string };

/**
 * One collection walked below an entry: an `array` gives one child per
 * element; `fields` gives one child per name in `keys` whose value is present
 * and not null, that name being the `keyColumn` value.
 */
export type RowsLevel =
  | { readonly field: string; readonly kind: "array" }
  | {
      readonly field: string;
      readonly keyColumn: string;
      readonly keys: readonly string[];
      readonly kind: "fields";
    };

/** How toRows() walks one response type (conformance R29 to R31). */
export interface RowsSpec {
  readonly columns: readonly RowsColumn[];
  readonly levels: readonly RowsLevel[];
  /** `items`: the entries are the `items` map; `response`: the response is the one entry. */
  readonly root: "items" | "response";
  /** `items` only: each item's `variants` entries follow its base entry. */
  readonly variants: boolean;
}
