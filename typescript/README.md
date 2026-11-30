# @cs2sh/client

npm package `@cs2sh/client`, a client for the cs2.sh API at `https://api.cs2.sh`.

## Install

```bash
npm install @cs2sh/client
```

## Quickstart

```ts
import { Client, bestAsk } from "@cs2sh/client";

const ITEM = "AK-47 | Redline (Field-Tested)";

const client = new Client(); // apiKey defaults to the CS2SH_API_KEY environment variable
const resp = await client.prices.latest({ items: [ITEM] });
const item = resp.items[ITEM];
if (!item) {
  console.log(`no data for ${ITEM}`);
} else {
  console.log(item.market_hash_name);
  for (const source of ["csfloat", "youpin", "buff"] as const) {
    console.log(`  ${source} ask: ${bestAsk(item, source) ?? "-"}`);
  }
}
```

## Links

- Documentation: https://cs2.sh/docs
- Full docs as text: https://cs2.sh/llms-full.txt
- OpenAPI spec: https://cs2.sh/openapi.yaml
- Changelog: https://github.com/open-mesa/cs2sh-sdks/blob/main/CHANGELOG.md

The live, sales and account routes are not yet in the public API docs.

## License

MIT. See `LICENSE`.
