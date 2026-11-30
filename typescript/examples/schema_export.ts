import { writeFileSync } from "node:fs";
import { Client, rowsToCsv } from "@cs2sh/client";
import { outputPath } from "./_runtime.js";

function padR(s: string, w: number): string {
  return s.length >= w ? s : s + " ".repeat(w - s.length);
}

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const client = new Client({ apiKey });
  const catalog = await client.schema();

  console.log(`schema_version: ${catalog.schema_version}`);
  console.log(`generated_at:   ${catalog.generated_at}`);
  console.log(`items:          ${catalog.counts.items}`);
  console.log(`collections:    ${catalog.counts.collections}\n`);

  console.log(`${padR("category", 16)} items`);
  const byCategory = Object.entries(catalog.counts.by_category).sort((a, b) => b[1] - a[1]);
  for (const [category, count] of byCategory) {
    console.log(`${padR(category, 16)} ${count}`);
  }

  const knives = Object.values(catalog.items).filter(
    (item) =>
      item.category === "skin" &&
      item.market_hash_name.startsWith("★") &&
      item.is_tradable &&
      (item.ids?.buff != null || item.ids?.youpin != null),
  );

  const columns = [
    "market_hash_name",
    "weapon",
    "finish",
    "wear",
    "paint_index",
    "buff_id",
    "youpin_id",
  ];
  const rows = knives.map((item) => ({
    market_hash_name: item.market_hash_name,
    weapon: item.weapon ?? null,
    finish: item.finish ?? null,
    wear: item.wear ?? null,
    paint_index: item.paint_index ?? null,
    buff_id: item.ids?.buff ?? null,
    youpin_id: item.ids?.youpin ?? null,
  }));

  const out = outputPath("schema_knives.csv");
  writeFileSync(out, rowsToCsv(columns, rows));
  console.log(`\nwrote ${out}`);
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
