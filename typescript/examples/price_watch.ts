import { Client, type LatestPricesResponse, bestAskEntry } from "@cs2sh/client";
import { watchIterations } from "./_runtime.js";

const COMPARE_SOURCES = ["csfloat", "youpin", "buff"] as const;
const WATCHLIST = [
  "AK-47 | Redline (Field-Tested)",
  "AWP | Asiimov (Field-Tested)",
  "★ Karambit | Doppler (Factory New)",
];

type PriceCarrier = Parameters<typeof bestAskEntry>[0];
type PriceEntry = NonNullable<ReturnType<typeof bestAskEntry>>;

function bestAskEntryFrom(item: PriceCarrier): PriceEntry | null {
  let best: PriceEntry | null = null;
  for (const source of COMPARE_SOURCES) {
    const entry = bestAskEntry(item, source);
    if (entry && (best == null || entry.price < best.price)) {
      best = entry;
    }
  }
  return best;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Formats a price in the response currency (USD unless `currency` was requested). */
function money(n: number | null | undefined): string {
  return n == null ? "-" : n.toFixed(2);
}

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const intervalSec = Number(process.env.CS2SH_WATCH_INTERVAL) || 60;
  const maxIterations = watchIterations();
  const client = new Client({ apiKey });

  /** Best ask per item as "price @ source", for spotting a move between polls. */
  const quotes = (res: LatestPricesResponse): Map<string, string> => {
    const out = new Map<string, string>();
    for (const [mhn, item] of Object.entries(res.items)) {
      const entry = bestAskEntryFrom(item);
      out.set(mhn, entry ? `${money(entry.price)} @ ${entry.source}` : "no asks");
    }
    return out;
  };

  let prev = quotes(await client.prices.latest({ items: WATCHLIST }));
  const suffix = maxIterations ? ` for ${maxIterations} poll(s)` : " (ctrl-c to stop)";
  console.log(`watching ${WATCHLIST.length} items every ${intervalSec}s${suffix}`);

  for (let iteration = 0; maxIterations == null || iteration < maxIterations; iteration++) {
    await sleep(intervalSec * 1_000);
    const next = quotes(await client.prices.latest({ items: WATCHLIST }));

    const stamp = new Date().toISOString();
    for (const [mhn, quote] of next) {
      const before = prev.get(mhn);
      const label = before === undefined ? "added  " : before === quote ? "same   " : "changed";
      console.log(`${stamp}  ${label}  ${mhn}  best ask ${quote}`);
    }
    for (const mhn of prev.keys()) {
      if (!next.has(mhn)) console.log(`${stamp}  removed  ${mhn}`);
    }

    prev = next;
  }
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
