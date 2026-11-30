# cs2.sh SDKs

Go, Python and TypeScript clients for the cs2.sh API at `https://api.cs2.sh`.

## Install

```bash
go get github.com/open-mesa/cs2sh-sdks/go
pip install cs2sh
npm install @cs2sh/client
```

## Layout

| Path | Contents |
| --- | --- |
| `go/` | Go module `github.com/open-mesa/cs2sh-sdks/go` |
| `python/` | Python package `cs2sh` |
| `typescript/` | npm package `@cs2sh/client` |
| `spec/` | The public OpenAPI spec and the live capabilities manifest (both copied verbatim), the SDK overlay, and the generated IR `ir.json` |
| `codegen/` | The IR builder, the Go, Python and TypeScript emitters, and the drift checks |
| `conformance/` | Language-neutral behavior rules and cases that every SDK runs in its tests |
| `shared/` | Captured API responses used as test fixtures, and the script that copies them into each SDK |
| `e2e/` | Live end-to-end runner across the three SDKs |
| `docs/` | Architecture, testing and release |
| `tools/` | `version.py`: the shared version in `VERSION` and every file that stamps it |
| `.github/workflows/` | CI and release |
| `CHANGELOG.md` | Release notes |

## Checks

```bash
uv run --project codegen python codegen/generate.py --check
python3 tools/version.py --check
(cd go && gofmt -l . && go vet ./... && go build ./... && go test -race -shuffle=on ./... && golangci-lint run ./...)
(cd python && uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run python tools/gen_async.py --check && uv run pytest)
(cd typescript && npm ci && npm test && npm run lint && npm run typecheck && npm run build && npm run examples:check && npm run e2e:check)
```

[docs/testing-and-release.md](docs/testing-and-release.md) has the details and the release steps.

## Links

- Documentation: https://cs2.sh/docs
- Full docs as text: https://cs2.sh/llms-full.txt
- OpenAPI spec: https://cs2.sh/openapi.yaml

The live, sales and account routes are not yet in the public API docs.

## License

MIT. See [LICENSE](LICENSE).
