import { writeFileSync } from "node:fs";
import { Client, rowsToCsv } from "@cs2sh/client";
import { outputPath } from "./_runtime.js";

const ITEM = "AK-47 | Redline (Field-Tested)";

function daysAgo(n: number): string {
  return new Date(Date.now() - n * 86_400_000).toISOString().slice(0, 10);
}

function fmt(n: number | null): string {
  return n == null ? "-" : n.toFixed(2);
}

type Row = {
  date: string;
  source: string;
  price: number | null;
  volume: number | null;
  supply: number | null;
};

const COLUMNS = ["date", "source", "price", "volume", "supply"];

function summarize(label: string, rows: Row[]): void {
  if (rows.length === 0) {
    console.log(`${label}: no data`);
    return;
  }
  const last = rows[rows.length - 1];
  const supply = last.supply == null ? "" : ` total_supply=${last.supply}`;
  console.log(
    `${label}: ${rows.length} buckets, ${rows[0].date}..${last.date}, latest price=${fmt(last.price)} volume=${last.volume ?? "-"}${supply}`,
  );
}

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const client = new Client({ apiKey });
  const start = daysAgo(365);

  const csfloat = await client.archive.csfloat({ items: [ITEM], start });
  const cfRows: Row[] = (csfloat.items[ITEM]?.data ?? []).map((b) => ({
    date: b.date,
    source: "csfloat",
    price: b.price,
    volume: b.volume,
    supply: null,
  }));
  summarize("archive.csfloat", cfRows);

  const steam = await client.archive.steam({ items: [ITEM], start, interval: "1d" });
  const stRows: Row[] = (steam.items[ITEM]?.data ?? []).map((b) => ({
    date: b.bucket.slice(0, 10),
    source: "steam_median",
    price: b.price,
    volume: b.volume,
    supply: null,
  }));
  summarize("archive.steam", stRows);

  const agg = await client.archive.history({
    items: [ITEM],
    start,
    sources: ["aggregate"],
    interval: "1d",
  });
  const agRows: Row[] = [];
  for (const b of agg.items[ITEM]?.data ?? []) {
    const a = b.aggregate;
    if (!a) {
      continue;
    }
    agRows.push({
      date: b.bucket.slice(0, 10),
      source: "aggregate",
      price: a.ask ?? null,
      volume: a.hourly_volume ?? null,
      supply: a.total_supply ?? null,
    });
  }
  summarize("archive.history[aggregate]", agRows);

  const rows = [...cfRows, ...stRows, ...agRows];
  const out = outputPath("archive_sales.csv");
  writeFileSync(out, rowsToCsv(COLUMNS, rows));
  console.log(`\nwrote ${out} (${rows.length} rows)`);
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
