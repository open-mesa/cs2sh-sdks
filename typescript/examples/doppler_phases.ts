import { writeFileSync } from "node:fs";
import {
  Client,
  PermissionDeniedError,
  type VersionCode,
  bestAsk,
  bestBid,
  getVariant,
  rowsToCsv,
} from "@cs2sh/client";
import { outputPath } from "./_runtime.js";

const ITEM = "★ Karambit | Doppler (Factory New)";
const RUBY: VersionCode = "ruby";
const COMPARE_SOURCES = ["csfloat", "youpin", "buff"] as const;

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

/** Formats a price in the response currency (USD unless `currency` was requested). */
function money(n: number | null): string {
  return n == null ? "-" : n.toFixed(2);
}

function padR(s: string, w: number): string {
  return s.length >= w ? s : s + " ".repeat(w - s.length);
}

function padL(s: string, w: number): string {
  return s.length >= w ? s : " ".repeat(w - s.length) + s;
}

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const client = new Client({ apiKey });
  const resp = await client.prices.latest({ items: [ITEM] });
  for (const e of resp.errors ?? []) {
    console.warn(`  ${e.item}: ${e.code} - ${e.message}`);
  }

  const item = resp.items[ITEM];
  if (!item) {
    console.log(`no data for ${ITEM}`);
    return;
  }

  const variants = Object.values(item.variants ?? {});
  console.log(`${item.market_hash_name}  (${variants.length} variants)`);
  if (variants.length === 0) {
    console.log("no variants on this item - nothing to show");
    return;
  }

  console.log(
    `\n${padR("version", 12)} ${padR("display_name", 14)} ${padL("bestAsk", 10)} ${padL("bestBid", 10)}`,
  );
  const rows: Array<{
    version: string;
    display_name: string;
    best_ask: number | null;
    best_bid: number | null;
  }> = [];
  for (const v of variants) {
    const ask = bestAskFrom(v);
    const bid = bestBidFrom(v);
    console.log(
      `${padR(v.version, 12)} ${padR(v.display_name, 14)} ${padL(money(ask), 10)} ${padL(money(bid), 10)}`,
    );
    rows.push({ version: v.version, display_name: v.display_name, best_ask: ask, best_bid: bid });
  }

  const ruby = getVariant(item, RUBY);
  if (ruby) {
    console.log(
      `\nphase "${RUBY}" present: ${ruby.display_name}, best ask ${money(bestAskFrom(ruby))}`,
    );
  } else {
    console.log(`\nphase "${RUBY}" not present on this item`);
  }

  const out = outputPath("doppler_phases.csv");
  writeFileSync(out, rowsToCsv(["version", "display_name", "best_ask", "best_bid"], rows));
  console.log(`\nwrote ${out}`);
}

main().catch((err) => {
  if (err instanceof PermissionDeniedError) {
    console.error(`plan gating: ${err.message}: upgrade your plan to call this endpoint`);
    process.exitCode = 1;
    return;
  }
  console.error(err);
  process.exitCode = 1;
});
