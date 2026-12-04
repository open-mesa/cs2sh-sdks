import { writeFileSync } from "node:fs";
import { Client, NotFoundError, toCsv } from "@cs2sh/client";
import { outputPath } from "./_runtime.js";

const ITEM = "AK-47 | Redline (Field-Tested)";
const MAX_PAGES = 3;

function daysAgo(n: number): string {
  return new Date(Date.now() - n * 86_400_000).toISOString().slice(0, 10);
}

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const client = new Client({ apiKey });
  const params = { market_hash_name: ITEM, start: daysAgo(30) };

  // pages() follows page.next_cursor; a page is fetched only when the loop
  // asks for it, so breaking out stops the requests. Every page's CSV starts
  // with the same header line, so later pages drop theirs.
  const csv: string[] = [];
  let pages = 0;
  let sales = 0;
  for await (const page of client.sales.csfloat.pages(params)) {
    pages += 1;
    sales += page.sales.length;
    const text = toCsv(page);
    csv.push(pages === 1 ? text : text.slice(text.indexOf("\r\n") + 2));
    console.log(`page ${pages}: ${page.sales.length} sales, more: ${page.page.has_next}`);
    if (pages >= MAX_PAGES) break;
  }

  // iter() yields sale rows one at a time across pages.
  let cheapest: number | null = null;
  let seen = 0;
  for await (const sale of client.sales.csfloat.iter({ ...params, currency: "USD" })) {
    seen += 1;
    if (sale.price != null && (cheapest === null || sale.price < cheapest)) cheapest = sale.price;
    if (seen >= 200) break;
  }
  console.log(`csfloat: cheapest of the last ${seen} sales ${cheapest ?? "-"} USD`);

  const out = outputPath("sales.csv");
  writeFileSync(out, csv.join(""));
  console.log(`wrote ${out} (${sales} CSFloat sales)`);
}

main().catch((err) => {
  if (err instanceof NotFoundError) {
    console.log("the sales routes are not deployed on this server yet");
    return;
  }
  console.error(err);
  process.exitCode = 1;
});
