# SDK Architecture

How the Go, Python and TypeScript SDKs are built from one description of the
API, and the checks that keep the three identical.

## The Pipeline

```
spec/public-openapi.yaml ----+
  (public spec, verbatim)    |
spec/overlay.yaml -----------+--> codegen/build_ir.py --> spec/ir.json --+--> emit_go.py         --> go/ generated layer
  (SDK additions)            |                                           +--> emit_python.py     --> python/ generated layer
spec/live-capabilities.json -+                                           +--> emit_typescript.py --> typescript/ generated layer
  (live manifest, verbatim)                                              |
                                                                         +--> check_fixtures, check_conformance
shared/fixtures/*.json  (real captured bodies) --------------------------+
conformance/cases/*.json (language-neutral behavior cases) --------------+
```

`spec/ir.json` is the one file every emitter and check reads. Nothing
downstream parses the OpenAPI spec or the overlay directly, so a naming or
typing decision is made once, in `build_ir.py`, and is identical in all three
languages.

## Layout

| Path | What it is | Edited by |
| --- | --- | --- |
| `spec/public-openapi.yaml` | Byte-for-byte copy of the public spec at `https://cs2.sh/openapi.yaml` | copy only, never edited |
| `spec/live-capabilities.json` | Copy of the live capabilities manifest, the document `GET /v1/live/capabilities` returns | copy only, never edited |
| `spec/overlay.yaml` | Every SDK-side addition to the spec | hand |
| `spec/ir.json` | The intermediate representation | `build_ir.py` only |
| `codegen/` | uv project: builder, emitters, drift checks, and `rows_ref.py` (the reference row flattener) | hand |
| `conformance/README.md` | Case format and the behavior rules (R1 to R31) | hand |
| `conformance/cases/*.json` | One behavior case per file | hand |
| `shared/fixtures/*.json` | Canonical captured response bodies | capture only |
| `shared/fixtures/PROVENANCE.md` | Where each fixture came from | hand |
| `shared/sync_fixtures.py` | Copies fixtures into `go/testdata`, `python/tests/fixtures`, `typescript/test/fixtures` | hand |
| `go/`, `python/`, `typescript/` | The SDKs: a generated layer plus a hand-written runtime | see below |
| `VERSION`, `tools/version.py` | The one version all three SDKs release under, and the tool that stamps and checks it | `tools/version.py set` |
| `.github/workflows/` | CI and release | hand |

## Sources Of Truth

When two sources disagree, the higher one wins: the API server's behavior,
then the public spec, then captured responses, then SDK source. The pipeline
decides where each enters:

- **The public spec** enters as `spec/public-openapi.yaml`, a verbatim copy
  that is never edited here.
- **Where the wire disagrees with the spec**, the correction goes in
  `spec/overlay.yaml`, backed by a captured response under `shared/fixtures/`
  or by the server's behavior.
- **Live routes** enter from `spec/live-capabilities.json`, a copy of the
  manifest the API serves at `GET /v1/live/capabilities`. Each data and
  options path must have a matching public POST operation. The raw and
  structured methods share one operation ID. The manifest's JSON Schemas
  (Draft 2020-12) are converted into named IR types, so a live schema change
  reaches the SDKs on the next build without overlay edits, unless it
  introduces a type the overlay must name.
- **Fixtures** are real bodies. They back wire-only fields and are the input
  to `check_fixtures.py`, which validates each against its operation's IR
  response type.
- **Internal checks.** Where this tree is developed, three more checks run:
  the two vendored inputs equal their upstream files, every overlay addition
  has its evidence, and every server route is either modeled or deliberately
  left out. They are not part of this tree, and `generate.py` reports each as
  skipped. Nothing here reads a file outside this tree to build or test.

## Price comparisons

The source order also determines tie breaks. The default comparison includes
CS.MONEY Market and its Instant Sell bid. LIS-SKINS and Skinport contribute
asks only. The helpers compare CS.MONEY Trade quotes only when the caller
selects `csmoney_trade`. Row and CSV exports retain all sources.

## The Overlay

`spec/overlay.yaml` sections, in file order:

| Section | Holds |
| --- | --- |
| `naming.words` | How a lower-case word is spelled inside an identifier (`csfloat` -> `CSFloat`, `youpin` -> `Youpin`) |
| `names.components` | Spec component -> SDK type name. Several components mapped to one name are merged: union of fields, required only where every source requires it, nullable where any source allows null; field types must agree |
| `names.inline` | Names for inline spec objects (`SchemaItem.rarity` -> `SchemaItemRarity`) |
| `enums` | Named enums; which spec sites they cover |
| `types` | Patches to converted types (`add_fields`, `set_fields`, `optional_fields`, `required_fields`, `field_order`) and SDK-owned types |
| `live` | How the capabilities manifest becomes types and operations: data and envelope names per pair, row paths, `$defs` and inline names, request fields |
| `operations` | Per-operation SDK metadata (below) |
| `fixtures` | Which operation each shared fixture answers; a fixture missing from this list fails `check_fixtures.py` |
| `runtime` | Defaults every SDK implements identically: base URL, key variable, timeout, retries, backoff, Retry-After cap, chunk size, fold markers, meta headers, error classes |
| `rows` | Per response type, how the generic row flattener walks it: `root` (`items` or `response`), the `series` path, `key_column` for a `name.*` step, `response_columns` |

YAML duplicate keys are a build error, because a silently dropped second key
once lost a patch.

Type references in the overlay use a short form: `string`,
`string:date-time`, `string:date`, `integer`, `number`, `boolean`, `any`,
`array<T>`, `map<T>`, `one_or_many<T>`, or a type name.

### Operation metadata

A public operation names its `openapi` operationId; method, path, params and
response come from the spec. An unreleased operation states them itself.
Either kind can carry:

- `namespace` and method name (from the id: `market.buff.history` is method
  `history` on namespace `market.buff`);
- `status`: `public` or `unreleased`;
- `plans`: which plans may call it (`demo`, `developer`, `scale`,
  `enterprise`, or `public` for no key);
- `params` and `query`: the GET query type, and per-key encoding (`csv` joins
  an array into one key);
- `chunking`: `items_field`, `size`, the fold codes (`missing_code` for an
  all-missing 404, `invalid_code` for an all-invalid 400), and `merge`
  (`overwrite`, or `variants` with the `base_series_field` that is empty on a
  phase-only chunk);
- `pagination`: `cursor_field`, `next_cursor_path`, `rows_path`, and
  `continuation: cursor_only` (the next request carries the cursor alone).

Live operations get the same fields from the `live` section and the manifest,
plus a `live` block (market, operation, page size, listing modes, sort fields,
the sibling structured, raw and options operation ids).

## The IR

`spec/ir.json` is deterministic: keys sorted, operations sorted by id, types
by name, ASCII-escaped, two-space indent, trailing newline. Two builds from the
same inputs are byte-identical, and `inputs` records the sha256 of each input
file, so a stale IR is visible in a diff.

Top level:

| Key | Contents |
| --- | --- |
| `ir_version` | Format version (1). Emitters refuse an unknown version |
| `generated_by`, `inputs` | Provenance and input hashes |
| `naming` | The word table |
| `runtime` | The overlay's runtime defaults |
| `operations` | Every operation, public and unreleased |
| `types` | Every named type reachable from an operation or `runtime.extra_response_types` |
| `fixtures` | File -> operation id |
| `rows` | Response type -> `root`, `variants`, `levels` and the full ordered `columns` list (see Rows below) |

A type is an object (`fields`, each with `name`, `type`, `required`,
`nullable`, `doc`, and optionally `large_integer`) or an enum
(`values`, `strict`). Every type carries `roles` (`request`, `response`, or
both, from reachability) and `sources` (the spec components or live schemas it
came from). A field type is one of `string` (optional `format`: `date-time`,
`date`, `uuid`), `integer`, `number`, `boolean`, `any`, `array{items}`,
`map{values}`, `one_or_many{items}`, or `named{name}`.

Two IR facts carry cross-SDK invariants into code:

- `strict` is true only for an enum reachable from a request. Response enums
  are always lenient: an unknown value parses.
- `large_integer` marks an integer that can exceed 2^53 (`SchemaItemIDs.c5game`).
  An emitter must keep every digit.

`required` means the key is always present; `nullable` means its value may be
null. They are independent, and an emitter must not collapse them where the
language can tell them apart.

### Live conversion

Each pair in the manifest (14 today) becomes three operations:

| Operation | Sends | Returns |
| --- | --- | --- |
| `live.<market>.<op>` | params plus `raw_response:false` | the structured envelope (`Live<Data>Response`) |
| `live.<market>.<op>_raw` | params only (the server defaults to raw) | `LiveRawResponse`, data untyped |
| `live.<market>.<op>_options` | `field`, `contains` and context | `LiveOptionsResponse` |

A pair whose `request_schema` has no `raw_response` (`youpin/inspect_links`)
has one response format: its call sends the params only, and it gets no `_raw`
operation.

`$defs` become `Live<Name>` types (overrides in `live.def_names`), and
structurally identical inline objects must share one name (`live.inline_names`)
or the build fails. A request's top-level fields are derived across
`oneOf`/`anyOf`/`allOf`/`if`/`then`/`else`, the same set the gateway accepts;
every one must have an entry in `live.request_fields`. `filters` and
`market_parameters` stay open maps, because their keys are per operation and
documented by the operation's `request_schema`.

## Generated Versus Hand-Written

Per SDK:

| Generated from the IR | Hand-written runtime | Hand-written helpers |
| --- | --- | --- |
| Models (one per object type) | Transport: auth, gzip, timeout, meta | Best ask and bid |
| Params types | Retries, backoff, Retry-After | Rows and CSV (walking the generated `rows` table) |
| Enums (strict or lenient by role) | Error classes | Orderbook depth |
| Endpoint methods and namespaces | Chunking, merge, fold | |
| Runtime defaults, the operation table, the `rows` table | Pagination (`pages`, `iter`), `live.follow` | Variant lookup |

Generated methods are thin: they pass the IR's operation metadata (path,
method, chunking, pagination, body constants) to the runtime. The runtime does
not know any endpoint by name; anything endpoint-specific belongs in the
overlay so all three languages get it at once.

Generated files, each headed by a do-not-edit line naming its emitter:

| SDK | Files |
| --- | --- |
| Go | `enums_gen.go`, `models_gen.go`, `endpoints_gen.go`, `ops_gen_test.go` (the conformance dispatch table) |
| Python | `src/cs2sh/enums.py`, `models.py`, `params.py`, `_spec.py`, `_namespaces.py`, `_async_namespaces.py` |
| TypeScript | `src/generated/types.ts`, `spec.ts`, `api.ts` |

Python also generates `_async_engine.py` from the hand-written `_engine.py`
with `python/tools/gen_async.py`, which is not part of this pipeline.

## Rows

The generic flattener (Go `Rows`, Python `to_rows`, TypeScript `toRows`) and
the CSV writer built on it know no endpoint by name. The overlay's `rows`
section declares, per response type, where the entries are and which series to
walk; `build_ir.py` turns that into the IR `rows` table with the complete
ordered column list (key, variant, the variant-only fields, response columns,
then each level's scalars with nested objects joined by `_`). Every SDK walks
that table under rules R29 to R31, and `codegen/rows_ref.py` is the reference
implementation that `check_conformance.py` uses to recompute every `rows`
case, so the three SDKs write byte-identical CSV. A response type missing from
the table is a usage error for the flattener; add it to the overlay to make it
tabular.

## Runtime Behavior

The runtime contract is the rule list in
[../conformance/README.md](../conformance/README.md) (R1 to R31): request
shape, item normalization and chunking, merge and fold, gzip, meta, retries
and Retry-After, error classes, unknown-field preservation, pagination, live,
and rows and CSV. Rules marked *(chosen)* are decisions taken where the design brief was
silent; change one only by changing the rule, its cases, and all three
runtimes together.

The defaults those rules refer to (timeout, retry count, retry statuses,
backoff, Retry-After cap, chunk size, fold markers, meta headers) live once in
`runtime` in the overlay and the IR. An SDK reads them from its generated
layer rather than restating them.

## Conformance

`conformance/cases/*.json` describe behavior without a language: canned HTTP
responses in, expected requests, results, meta, errors and sleeps out. Each
SDK runs every case through its own mock transport, inside its normal test
command, with an injectable clock and sleeper so retry delays are asserted,
not waited. A case with
`depends_on_unreleased: true` covers an unreleased route; it still runs, since
the SDKs ship those routes.

`check_conformance.py` keeps the cases honest without an SDK: the format is
valid, every operation and parameter exists in the IR, requests use the
operation's method and path, fixtures resolve, every public operation is
covered, a case sets every required parameter (unless it expects a usage
error or sends a cursor), where the expected result follows from the canned
bodies alone the result checks are evaluated against them, and every `rows`
case is recomputed with `codegen/rows_ref.py`.

## Drift Checks

`codegen/generate.py --check` runs them all and changes nothing; each also
runs alone. `--no-emit` leaves out the three emitter steps, for a machine
without the Go and Node toolchains.

| Step | Compares | A failure means |
| --- | --- | --- |
| `build_ir --check` | Inputs vs `spec/ir.json` | The IR is stale, or the overlay no longer fits the spec or manifest (unused or mismatched overlay entry, an `evidence` key in the overlay, unnamed component, type conflict) |
| `emit_go`, `emit_python`, `emit_typescript` | IR vs generated layer | Generated code is stale, or a stale generated file is left over |
| `check_fixtures` | Each fixture vs its operation's IR response type | A field the IR lacks, a required field missing, a non-nullable null, a wrong type, a value outside the IR enum (it would still parse, but the vocabulary is stale), or an unlisted fixture |
| `check_spec`, `check_evidence`, `check_coverage` | Internal, see Sources Of Truth | Not part of this tree; reported as skipped |
| `check_conformance` | Cases vs IR and fixtures | A case that names a missing operation or parameter, omits a required one, contradicts its own canned responses, or expects rows the reference flattener does not give |
| `sync_fixtures --check` | `shared/fixtures` vs the three copies | Run `python3 shared/sync_fixtures.py` |
| `check_version` | `VERSION` vs every stamped version (`tools/version.py --check`) | A version was edited by hand; run `python3 tools/version.py set X.Y.Z` |

## Commands

From the repository root:

```bash
uv run --project codegen python codegen/generate.py           # rebuild the IR and generated code, then check
uv run --project codegen python codegen/generate.py --check   # change nothing; exit 1 on drift
uv run --project codegen python codegen/generate.py --check --no-emit  # the same without the emitters
uv run --project codegen python codegen/build_ir.py           # just the IR
uv run --project codegen python codegen/check_fixtures.py     # any single check
python3 shared/sync_fixtures.py                               # copy fixtures into the SDKs
```

## Adding Or Changing An Endpoint

1. **Public route** (in the public spec): copy the updated spec into
   `spec/public-openapi.yaml`. Add an `operations` entry naming its
   operationId, plans, and any chunking, query encoding or pagination. Name
   every new component in `names.components`. Capture a real response into
   `shared/fixtures/`, list it under `fixtures`, and record it in
   `PROVENANCE.md`.
2. **Unreleased route**: add the operation with method, path, params and
   response, and its types under `types`, with a fixture captured from the
   server.
3. **Live pair**: the manifest drives it. Add the pair to `live.pairs` (and
   `live.rows` if it has a row array), name any new `$defs` or inline objects
   the builder asks about, and add new top-level body fields to
   `live.request_fields`.
4. **Wire-only field** on an existing type: an `add_fields` or `set_fields`
   patch, backed by a fixture.
5. **Tabular response**: add it to the overlay's `rows` section and a
   `rows-*` case (`codegen/rows_ref.py <Type> <fixture>` prints the expected
   lines).
6. Add conformance cases for any new behavior (a new merge mode, a new
   pagination shape). Plain new operations need one request-shape case.
7. Run `generate.py`, then `generate.py --check`, `sync_fixtures.py`, and each
   SDK's suite. A new
   endpoint needs no hand-written SDK code unless it brings new runtime
   behavior; then all three runtimes change together, with their cases.
