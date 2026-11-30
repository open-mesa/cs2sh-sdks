# Testing And Release

## Local Verification Ladder

Run the narrowest thing that covers the change, then widen. Every command
runs from the repository root.

**The spec and every generated layer** (IR, emitters, fixtures, conformance
cases, version stamps):

```bash
uv run --project codegen python codegen/generate.py --check
```

**One SDK** (each suite includes its conformance runner):

```bash
(cd go         && gofmt -l . && go vet ./... && go build ./... && go test -race -shuffle=on ./... && golangci-lint run ./...)
(cd python     && uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run python tools/gen_async.py --check && uv run pytest)
(cd typescript && npm ci && npm test && npm run lint && npm run typecheck && npm run build)
```

TypeScript examples and e2e sources have separate tsconfigs and are **not**
covered by `npm run typecheck`:

```bash
(cd typescript && npm run examples:check && npm run e2e:check)
```

**All three, plus live probes:**

```bash
node e2e/run-live-e2e.mjs --profile comprehensive
```

The runner shells out to each toolchain for static checks, compiles and runs the
examples, then executes a live probe per SDK (`typescript/e2e/`,
`python/e2e/live_e2e.py`, `go/e2e/live_e2e`). It reads the key from the
`CS2SH_API_KEY` environment variable, or from `--env-file <path>`.

Flags worth knowing:

| Flag | Effect |
| --- | --- |
| `--sdk go,python` | Restrict to named SDKs |
| `--skip-live-probes` | Static checks and examples only, no network |
| `--skip-static` / `--skip-examples` | Narrow the phase |
| `--allow-plan-gated` | Treat 403 from scale-only routes as a pass |
| `--dry-run` | Print the command plan without executing |
| `--env-file <path>` | Read `CS2SH_API_KEY` from this file instead of the environment |
| `--timeout-ms <n>` | Per-command timeout, default 10 min |

Artifacts land in `.e2e-runs/<timestamp>/`, which is gitignored. Use
`--allow-plan-gated` when the available key is developer or DEMO tier, since
history, liquidity, archive, and CSFloat book routes will 403.

## Release

All three SDKs release together under the one version in `VERSION`:
`@cs2sh/client` on npm, `cs2sh` on PyPI, and the Go module
`github.com/open-mesa/cs2sh-sdks/go`. Go tags are `go/vX.Y.Z`; the release tag
is `vX.Y.Z`.

### Cutting a release

1. `python3 tools/version.py set X.Y.Z` writes the version to `VERSION` and to
   every stamped site: `go/client.go` (`userAgentDefault`),
   `python/pyproject.toml`, `python/src/cs2sh/_version.py`, `python/uv.lock`,
   `typescript/package.json`, and both version fields of
   `typescript/package-lock.json`. `python3 tools/version.py --check` (also a
   `generate.py` step) fails when any site differs.
2. In `CHANGELOG.md`, rename `## Unreleased` to `## X.Y.Z - YYYY-MM-DD`. That
   section becomes the GitHub release notes; `python3 tools/version.py notes
   X.Y.Z` prints it, and the release fails without it.
3. Run the ladder above, commit, and push the tag `vX.Y.Z` on that commit. Do
   not create `go/vX.Y.Z` by hand; the release workflow pushes it.
4. Approve the waiting `release` environment deployment.

### Workflows

| Workflow | Runs on | Does |
| --- | --- | --- |
| `ci.yml` | push to `main`, pull requests, and calls from `release.yml` | `generate.py --check` with Go, Node and uv installed, `version.py --check`, and the e2e runner's unit tests; Go 1.23 and stable (gofmt, vet, build, `test -race -shuffle=on`, golangci-lint); Python 3.9 to 3.13 (ruff, ruff format, `gen_async --check`, pytest; mypy on 3.12); Node 18, 20 and 22 (`npm ci`, test, lint, typecheck, build, `examples:check`, `e2e:check`) |
| `release.yml` | a pushed tag `v*` | Fails unless the tag is `v` plus `VERSION`, every site matches, and the changelog section exists; runs `ci.yml`; builds the Python distributions; then, in the `release` environment, publishes to PyPI (trusted publishing), publishes to npm (trusted publishing, provenance, public access; skipped when that version is already on npm), and pushes `go/vX.Y.Z` at the same commit and asks `proxy.golang.org` for it; last, creates the GitHub release from the changelog section. Each job holds only the permissions it needs, and no job holds a token |

### One-time setup

Done once, by the repository owner, before the first release:

1. **GitHub.** In `open-mesa/cs2sh-sdks`, an environment named `release` with
   a required reviewer, limited to tags `v*`. A tag ruleset that covers `go/v*`
   must let GitHub Actions create those tags.
2. **npm.** The organization `cs2sh` (the `@cs2sh` scope). npm accepts a
   trusted publisher only for a package that already exists, so the first
   version is published once by hand from the tagged commit (`npm publish
   --access public` in `typescript/`; that version has no provenance, and
   `release.yml` then skips npm for it). Then add the trusted publisher to
   `@cs2sh/client`: GitHub Actions, owner `open-mesa`, repository
   `cs2sh-sdks`, workflow `release.yml`, environment `release`.
3. **PyPI.** A pending trusted publisher for the project `cs2sh`: owner
   `open-mesa`, repository `cs2sh-sdks`, workflow `release.yml`, environment
   `release`. The first run of `release.yml` creates the project.
4. **Go.** Nothing to register. The first `go/vX.Y.Z` tag and the proxy
   request make the module visible on `pkg.go.dev`.

## Fixtures

`shared/fixtures/` is canonical, and each SDK holds a byte-identical copy
(`go/testdata/`, `python/tests/fixtures/`, `typescript/test/fixtures/`).
`python3 shared/sync_fixtures.py` copies them and deletes copies with no
canonical file; `--check` exits 1 on drift without changing anything. Run the
check before claiming an SDK change done.
