import { writeFileSync } from "node:fs";
import { Client, mid, rowsToCsv, spread } from "@cs2sh/client";
import { outputPath } from "./_runtime.js";

const ITEM = "AK-47 | Redline (Field-Tested)";
const LEVELS = 10;

/** Formats a price in the response currency (USD unless `currency` was requested). */
function money(n: number | null): string {
  return n == null ? "-" : n.toFixed(2);
}

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const client = new Client({ apiKey });
  const start = new Date(Date.now() - 2 * 86_400_000).toISOString();
  const end = new Date().toISOString();

  // Use filtered history instead of the full Steam latest dump.
  const resp = await client.market.steam.history({ items: [ITEM], start, end, interval: "1h" });
  const series = resp.items[ITEM];
  if (!series || series.data.length === 0) {
    console.log(`no Steam order-book history for ${ITEM} in the last 2 days`);
    return;
  }

  const snap = series.data[series.data.length - 1];
  const { top, depth } = snap;

  console.log(`${ITEM} @ ${snap.bucket}  (collected ${snap.collected_at})`);
  console.log(
    `best ask ${money(top.ask)}  best bid ${money(top.bid)}  mid ${money(mid(top))}  spread ${money(spread(top))}`,
  );
  console.log(`ask levels ${depth.ask_levels}  bid levels ${depth.bid_levels}\n`);

  const rows: Array<{ side: string; level: number; price: number; volume: number }> = [];
  console.log(
    `${"lvl".padStart(3)}  ${"bid price".padStart(11)} ${"bid vol".padStart(8)}    ${"ask price".padStart(11)} ${"ask vol".padStart(8)}`,
  );
  const n = Math.min(LEVELS, Math.max(depth.bids.prices.length, depth.asks.prices.length));
  for (let i = 0; i < n; i++) {
    const bp = depth.bids.prices[i];
    const bv = depth.bids.volumes[i];
    const ap = depth.asks.prices[i];
    const av = depth.asks.volumes[i];
    const bidCol =
      bp == null
        ? `${" ".repeat(11)} ${" ".repeat(8)}`
        : `${money(bp).padStart(11)} ${String(bv).padStart(8)}`;
    const askCol = ap == null ? "" : `${money(ap).padStart(11)} ${String(av).padStart(8)}`;
    console.log(`${String(i + 1).padStart(3)}  ${bidCol}    ${askCol}`);
    if (bp != null) {
      rows.push({ side: "bid", level: i + 1, price: bp, volume: bv });
    }
    if (ap != null) {
      rows.push({ side: "ask", level: i + 1, price: ap, volume: av });
    }
  }

  const out = outputPath("orderbook_depth.csv");
  writeFileSync(out, rowsToCsv(["side", "level", "price", "volume"], rows));
  console.log(`\nwrote ${out}`);
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
