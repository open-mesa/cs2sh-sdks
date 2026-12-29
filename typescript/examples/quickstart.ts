import { Client, bestAsk, bestBid } from "@cs2sh/client";

const ITEM = "AK-47 | Redline (Field-Tested)";
const COMPARE_SOURCES = ["csfloat", "youpin", "buff", "csmoney", "lisskins"] as const;

type PriceCarrier = Parameters<typeof bestAsk>[0];

function bestAskFrom(item: PriceCarrier): number | null {
  const prices = COMPARE_SOURCES.map((source) => bestAsk(item, source)).filter(
    (p): p is number => p != null,
  );
  return prices.length === 0 ? null : Math.min(...prices);
}

function bestBidFrom(item: PriceCarrier): number | null {
  const prices = COMPARE_SOURCES.map((source) => bestBid(item, source)).filter(
    (p): p is number => p != null,
  );
  return prices.length === 0 ? null : Math.max(...prices);
}

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const client = new Client({ apiKey });
  const resp = await client.prices.latest({ items: [ITEM] });
  const item = resp.items[ITEM];
  if (!item) {
    console.log(`no data for ${ITEM}`);
    return;
  }

  console.log(item.market_hash_name);
  console.log(`  best ask: ${bestAskFrom(item) ?? "-"}`);
  console.log(`  best bid: ${bestBidFrom(item) ?? "-"}`);
  for (const source of COMPARE_SOURCES) {
    console.log(`  ${source} ask: ${bestAsk(item, source) ?? "-"}`);
  }
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
