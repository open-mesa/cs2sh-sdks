import { writeFileSync } from "node:fs";
import { Client, rowsToCsv } from "@cs2sh/client";
import { outputPath } from "./_runtime.js";

const WATCHLIST = [
  "AK-47 | Redline (Field-Tested)",
  "AWP | Asiimov (Field-Tested)",
  "★ Karambit | Doppler (Factory New)",
];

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
  const resp = await client.liquidity.items(); // full daily dump
  console.log(`run_date: ${resp.run_date}\n`);

  console.log(`${padR("item", 42)} ${padR("liquidity", 20)} estimated_sale_time`);
  const rows: Array<{
    market_hash_name: string;
    liquidity: string | null;
    estimated_sale_time: string | null;
  }> = [];
  for (const name of WATCHLIST) {
    const item = resp.items[name];
    console.log(
      `${padR(name, 42)} ${padR(item?.liquidity ?? "-", 20)} ${item?.estimated_sale_time ?? "-"}`,
    );
    rows.push({
      market_hash_name: name,
      liquidity: item?.liquidity ?? null,
      estimated_sale_time: item?.estimated_sale_time ?? null,
    });
  }

  const out = outputPath("liquidity.csv");
  writeFileSync(out, rowsToCsv(["market_hash_name", "liquidity", "estimated_sale_time"], rows));
  console.log(`\nwrote ${out}`);
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
