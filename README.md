# cs2.sh SDKs: CS2 price API for Python, TypeScript and Go

Clients for the cs2.sh CS2 skin price API (`https://api.cs2.sh`), with prices
from CSFloat, Buff163, Youpin, Steam, Skinport and C5Game.

| Language | Install | Package |
| --- | --- | --- |
| Go | `go get github.com/open-mesa/cs2sh-sdks/go` | [go/](go/README.md) |
| Python | `pip install cs2sh` | [python/](python/README.md) |
| TypeScript | `npm install @cs2sh/client` | [typescript/](typescript/README.md) |

All three read your API key from the `CS2SH_API_KEY` environment variable
unless you pass one.

## Quickstart

Python:

```python
from cs2sh import Client, best_ask

with Client() as client:
    resp = client.prices.latest(["AK-47 | Redline (Field-Tested)"])
    for name, item in resp.items.items():
        print(name, best_ask(item, "csfloat"))
```

TypeScript:

```ts
import { Client, bestAsk } from "@cs2sh/client";

const client = new Client();
const resp = await client.prices.latest({ items: ["AK-47 | Redline (Field-Tested)"] });
for (const [name, item] of Object.entries(resp.items)) {
  console.log(name, bestAsk(item, "csfloat"));
}
```

Go:

```go
client := cs2sh.New()
resp, err := client.Prices.Latest(context.Background(), cs2sh.LatestPricesParams{
	Items: []string{"AK-47 | Redline (Field-Tested)"},
})
if err != nil {
	log.Fatal(err)
}
for name, item := range resp.Items {
	if ask := cs2sh.BestAsk(item, cs2sh.SourceCSFloat); ask != nil {
		fmt.Println(name, *ask)
	}
}
```

Each package README has a complete example, and each SDK has an `examples/`
directory.

## Links

- Documentation: https://cs2.sh/docs
- Full docs as text: https://cs2.sh/llms-full.txt
- OpenAPI spec: https://cs2.sh/openapi.yaml
- Docs MCP server: https://cs2.sh/mcp [![mcptry](https://mcptry.com/badge/sh.cs2/docs)](https://mcptry.com/servers/sh.cs2/docs)
- Changelog: [CHANGELOG.md](CHANGELOG.md)

The live, sales and account routes are not yet in the public API docs.

## License

MIT. See [LICENSE](LICENSE).
