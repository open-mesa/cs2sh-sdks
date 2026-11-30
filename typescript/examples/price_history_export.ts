import { writeFileSync } from "node:fs";
import { Client, toCsv, toRows } from "@cs2sh/client";
import { outputPath } from "./_runtime.js";

const ITEMS = ["AK-47 | Redline (Field-Tested)", "AWP | Asiimov (Field-Tested)"];

function daysAgo(n: number): string {
  return new Date(Date.now() - n * 86_400_000).toISOString().slice(0, 10);
}

function fmt(n: unknown): string {
  return typeof n === "number" ? n.toFixed(2) : "-";
}

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const client = new Client({ apiKey });
  const start = daysAgo(30);

  const history = await client.prices.history({ items: ITEMS, start, interval: "1d" });
  for (const e of history.errors ?? []) {
    console.warn(`  ${e.item}: ${e.code} - ${e.message}`);
  }
  // One row per (item, variant, bucket); every source's OHLC fields become
  // columns such as buff_close_ask, prices in the response currency. toCsv
  // writes the same rows with the same columns.
  const rows = toRows(history);
  console.log(
    `prices.history: ${rows.length} (item, bucket) rows in ${history.currency}, ${history.start} to ${history.end}`,
  );
  for (const r of rows.slice(0, 3)) {
    console.log(
      `  ${String(r.bucket).slice(0, 10)}  ${String(r.market_hash_name).padEnd(34)}  buff close_ask=${fmt(r.buff_close_ask)}  steam close_ask=${fmt(r.steam_close_ask)}`,
    );
  }
  const priceOut = outputPath("price_history.csv");
  writeFileSync(priceOut, toCsv(history));
  console.log(`wrote ${priceOut}`);

  // BUFF float and fade buckets: one row per point of each bucket's series,
  // with the bucket's id, type and float range on every row.
  const buff = await client.market.buff.history({ items: ITEMS, start, interval: "1d" });
  for (const e of buff.errors ?? []) {
    console.warn(`  ${e.item}: ${e.code} - ${e.message}`);
  }
  const buffRows = toRows(buff);
  const buffOut = outputPath("buff_history.csv");
  writeFileSync(buffOut, toCsv(buff));
  console.log(
    `market.buff.history: ${buffRows.length} bucket points across ${Object.keys(buff.items).length} items`,
  );
  console.log(`wrote ${buffOut}`);
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
