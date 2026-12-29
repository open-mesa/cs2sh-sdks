# @cs2sh/client: TypeScript client for the cs2.sh CS2 price API

npm package `@cs2sh/client`, a client for the cs2.sh CS2 skin price API at
`https://api.cs2.sh`, with prices from Youpin, BUFF, CSFloat, Steam, Skinport, C5Game, CS.MONEY, and LIS-SKINS.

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
  for (const source of ["csfloat", "youpin", "buff", "csmoney", "lisskins"] as const) {
    console.log(`  ${source} ask: ${bestAsk(item, source) ?? "-"}`);
  }
}
```

## Marketplace prices

`csmoney` returns the lowest Market listing and the Instant Sell price.
`lisskins` returns the lowest listing and the listing count.
The best ask and bid helpers exclude CS.MONEY Trade by default.
Use `bestAsk(item, "csmoney_trade")` for an ask in trade balance.

`client.live.csmoney` provides [live Market and trade bot listings](https://cs2.sh/docs/live-csmoney),
listing details, and trade-in status.

```ts
const result = await client.live.csmoney.botListings({ market_hash_name: ITEM });
console.log(result.data.listings);
```

`client.steamFx()` and `client.steamFxHistory()` return [Steam exchange rates](https://cs2.sh/docs/fx-steam).

## Examples

- [quickstart.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/quickstart.ts): the latest ask for one item on CSFloat, Youpin, BUFF, CS.MONEY, and LIS-SKINS
- [price_watch.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/price_watch.ts): poll the latest prices of a watchlist and print each change
- [price_history_export.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/price_history_export.ts): OHLC price history and BUFF float and fade history to CSV
- [archive_sales.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/archive_sales.ts): CSFloat and Steam sale history beside archive prices, to CSV
- [sales_pages.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/sales_pages.ts): page through recent CSFloat sales of one item, to CSV
- [live_follow.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/live_follow.ts): a live CSFloat listings call, then its follow-up queries
- [orderbook_depth.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/orderbook_depth.ts): Steam orderbook snapshots and the latest depth, to CSV
- [doppler_phases.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/doppler_phases.ts): the latest price of each Doppler phase of one item, to CSV
- [liquidity.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/liquidity.ts): every item's liquidity, to CSV
- [schema_export.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/schema_export.ts): the item schema's counts, and its knives to CSV
- [account.ts](https://github.com/open-mesa/cs2sh-sdks/blob/main/typescript/examples/account.ts): the calling key's plan, limits and live allowance

## Links

- Documentation: https://cs2.sh/docs
- Docs on GitHub: https://github.com/open-mesa/cs2-price-api
- Full docs as text: https://cs2.sh/llms-full.txt
- OpenAPI spec: https://cs2.sh/openapi.yaml
- Pricing: https://cs2.sh/pricing

Try the API: sign up at https://cs2.sh, open a demo key ticket in the [cs2.sh Discord](https://discord.gg/5AJemzwBtq) and enter the account ID from your dashboard for a free 24-hour demo key that can call every endpoint.

## License

MIT. See `LICENSE`.
