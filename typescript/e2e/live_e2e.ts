import {
  Client,
  NotFoundError,
  PermissionDeniedError,
  type ResponseMeta,
  type SchemaItem,
  type SchemaResponse,
} from "@cs2sh/client";

const ITEM = "AK-47 | Redline (Field-Tested)";
const DOPPLER = "★ Karambit | Doppler (Factory New)";

const allowPlanGated = process.env.CS2SH_ALLOW_PLAN_GATED === "1";
const largeDumps = process.env.CS2SH_E2E_LARGE_DUMPS !== "0";
const chunking = process.env.CS2SH_E2E_CHUNKING !== "0";

function daysAgo(n: number): string {
  return new Date(Date.now() - n * 86_400_000).toISOString().slice(0, 10);
}

function isPlanGated(err: unknown): boolean {
  return err instanceof PermissionDeniedError;
}

/**
 * Run one probe. `gated`: a 403 is reported as plan gated when the runner
 * allows it. `unreleased`: the route may not be in production yet, so a 404
 * is reported as not deployed instead of failing. Returns
 * whether the probe succeeded.
 */
async function step(
  name: string,
  fn: () => Promise<void>,
  gated = false,
  unreleased = false,
): Promise<boolean> {
  const start = Date.now();
  try {
    await fn();
    console.log(`ok ${name} ${Date.now() - start}ms`);
    return true;
  } catch (err) {
    if (unreleased && err instanceof NotFoundError) {
      console.log(`not deployed ${name}`);
      return false;
    }
    if (gated && allowPlanGated && isPlanGated(err)) {
      console.log(`plan gated ${name}`);
      return false;
    }
    throw err;
  }
}

/** The live response carries a non-enumerable meta with the X-Request-ID. */
function checkMeta(name: string, res: { meta: ResponseMeta }): void {
  if (res.meta.status !== 200 || !res.meta.requestId) {
    throw new Error(`${name} meta missing status or request id: ${JSON.stringify(res.meta)}`);
  }
  if ("meta" in JSON.parse(JSON.stringify(res))) {
    throw new Error(`${name} meta leaked into JSON`);
  }
}

function pickRegularNames(schema: SchemaResponse, count: number): string[] {
  const names: string[] = [];
  for (const [name, item] of Object.entries(schema.items) as Array<[string, SchemaItem]>) {
    if (item.variant || name.includes(" | Phase ") || name.includes(" | Ruby")) continue;
    if (!item.is_tradable) continue;
    names.push(name);
    if (names.length >= count) break;
  }
  return names;
}

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) throw new Error("CS2SH_API_KEY is required");

  const client = new Client({ apiKey, requestsPerSecond: 2 });
  let schema: SchemaResponse | undefined;

  await step("health", async () => {
    const res = await new Client().health();
    if (!res.status) throw new Error("health response missing status");
  });

  await step("schema", async () => {
    schema = await client.schema();
    if (!schema.schema_version || Object.keys(schema.items).length === 0) {
      throw new Error("schema response missing catalog");
    }
    const sticker = schema.items["Sticker | 00 Nation (Glitter) | Rio 2022"];
    if (sticker?.ids?.c5game && sticker.ids.c5game !== "1057744043233132544") {
      throw new Error(`c5game id lost precision: ${sticker.ids.c5game}`);
    }
    for (const entry of Object.values(schema.items)) {
      const id = entry.ids?.c5game as unknown;
      if (id !== undefined && typeof id !== "string") {
        throw new Error(`c5game id parsed as ${typeof id}: ${entry.market_hash_name}`);
      }
    }
    if (!schema.items[ITEM]?.wear_float_range) {
      throw new Error(`schema ${ITEM} missing wear_float_range`);
    }
  });

  await step("fx", async () => {
    const res = await client.fx();
    if (res.base !== "USD" || res.rates.EUR === undefined) {
      throw new Error("fx response missing USD base or EUR rate");
    }
    checkMeta("fx", res);
  });

  const liveSchema = schema;
  if (!liveSchema) throw new Error("schema probe did not run");
  const names = pickRegularNames(liveSchema, chunking ? 125 : 12);
  const item = liveSchema.items[ITEM] ? ITEM : names[0];
  const doppler = liveSchema.items[DOPPLER] ? DOPPLER : item;
  const start = daysAgo(7);
  const archiveStart = daysAgo(30);
  const steamArchiveStart = daysAgo(365);

  await step("prices.latest filtered", async () => {
    const res = await client.prices.latest({ items: [item, doppler] });
    if (!res.items[item]) throw new Error("filtered latest missing requested item");
  });

  await step("prices.latest currency+sources", async () => {
    const res = await client.prices.latest({
      items: [item],
      sources: ["buff", "steam"],
      currency: "EUR",
    });
    if (res.currency !== "EUR") throw new Error(`expected EUR, got ${res.currency}`);
    const allowed = new Set(["market_hash_name", "variants", "buff", "steam"]);
    const extra = Object.keys(res.items[item] ?? {}).filter((key) => !allowed.has(key));
    if (extra.length > 0) throw new Error(`sources filter leaked ${extra.join(",")}`);
  });

  if (chunking) {
    await step("prices.latest chunked", async () => {
      const res = await client.prices.latest({ items: names });
      if (Object.keys(res.items).length === 0 && (res.errors?.length ?? 0) === 0) {
        throw new Error("chunked latest returned no items and no errors");
      }
      checkMeta("chunked latest", res);
    });
  }

  if (largeDumps) {
    await step("prices.latestAll", async () => {
      const res = await client.prices.latestAll();
      if (Object.keys(res.items).length === 0) throw new Error("latestAll returned no items");
    });
    await step("market.steam.latest", async () => {
      const res = await client.market.steam.latest();
      if (Object.keys(res.items).length === 0) throw new Error("steam latest returned no items");
    });
  }

  await step("market.buff.latest", async () => {
    const res = await client.market.buff.latest();
    if (Object.keys(res.items).length === 0) throw new Error("buff latest returned no items");
  });

  await step(
    "prices.history",
    async () => {
      const res = await client.prices.history({ items: [item], start, interval: "1d" });
      if (!res.start || !res.end) throw new Error("history response missing range");
    },
    true,
  );

  await step(
    "market.buff.history",
    async () => {
      const res = await client.market.buff.history({ items: [doppler], start, interval: "1d" });
      if (!res.start || !res.end) throw new Error("buff history response missing range");
    },
    true,
  );

  await step(
    "market.steam.history",
    async () => {
      const res = await client.market.steam.history({ items: [item], start, interval: "1d" });
      if (!res.start || !res.end) throw new Error("steam history response missing range");
    },
    true,
  );

  await step(
    "liquidity.items",
    async () => {
      const res = await client.liquidity.items();
      if (!res.run_date || Object.keys(res.items).length === 0) {
        throw new Error("liquidity response missing data");
      }
    },
    true,
  );

  await step(
    "archive.history",
    async () => {
      const res = await client.archive.history({
        items: [item],
        start: archiveStart,
        interval: "1d",
      });
      if (!res.start || !res.end) throw new Error("archive history response missing range");
    },
    true,
  );

  await step(
    "archive.csfloat",
    async () => {
      const res = await client.archive.csfloat({ items: [item], start: archiveStart });
      if (!res.start || !res.end) throw new Error("archive csfloat response missing range");
    },
    true,
  );

  await step(
    "archive.steam",
    async () => {
      const res = await client.archive.steam({
        items: [item],
        start: steamArchiveStart,
        interval: "1d",
      });
      if (!res.start || !res.end) throw new Error("archive steam response missing range");
      const bucket = res.items[item]?.data[0];
      if (bucket && !("raw_price" in bucket))
        throw new Error("archive steam bucket lacks raw_price");
    },
    true,
  );

  await step(
    "market.csfloat.latest currency",
    async () => {
      const res = await client.market.csfloat.latest({ currency: "EUR" });
      if (res.currency !== "EUR") throw new Error(`expected EUR, got ${res.currency}`);
      if (Object.keys(res.items).length === 0) throw new Error("csfloat latest returned no items");
    },
    true,
  );

  await step(
    "market.csfloat.history",
    async () => {
      const res = await client.market.csfloat.history({
        items: [doppler],
        start: daysAgo(3),
        interval: "1d",
      });
      if (res.interval !== "1d" || !res.start) throw new Error("csfloat history missing range");
    },
    true,
  );

  await step(
    "archive.buff",
    async () => {
      const res = await client.archive.buff({ items: [item], start: archiveStart });
      if (!res.start || !res.end) throw new Error("archive buff response missing range");
    },
    true,
  );

  await step(
    "archive.youpin",
    async () => {
      const res = await client.archive.youpin({ items: [item], start: daysAgo(7) });
      if (!res.start || !res.end) throw new Error("archive youpin response missing range");
      for (const series of Object.values(res.items[item]?.intervals ?? {})) {
        if (series.data.length !== series.count) throw new Error("youpin series count mismatch");
      }
    },
    true,
  );

  // Unreleased routes: a 404 means production does not serve them yet.
  await step(
    "account",
    async () => {
      const res = await client.account();
      if (!res.plan || !Array.isArray(res.endpoints)) throw new Error("account missing plan");
      checkMeta("account", res);
    },
    false,
    true,
  );

  await step(
    "sales.csfloat",
    async () => {
      const res = await client.sales.csfloat({ market_hash_name: item, start: daysAgo(30) });
      if (!Array.isArray(res.sales) || !res.page) throw new Error("sales page missing rows");
      checkMeta("sales.csfloat", res);
    },
    true,
    true,
  );

  await step(
    "sales.youpin iter",
    async () => {
      let rows = 0;
      for await (const sale of client.sales.youpin.iter({ market_hash_name: item })) {
        if (!sale.sale_id) throw new Error("youpin sale missing sale_id");
        rows += 1;
        if (rows >= 5) break;
      }
    },
    true,
    true,
  );

  const live = await step(
    "live.capabilities",
    async () => {
      const res = await client.live.capabilities();
      if (res.markets.length === 0) throw new Error("live capabilities lists no market");
    },
    false,
    true,
  );
  if (live) {
    // At most one structured call per market.
    await step(
      "live.csfloat.listings",
      async () => {
        const res = await client.live.csfloat.listings({ market_hash_name: item });
        if (!Array.isArray(res.data.listings)) throw new Error("csfloat listings missing rows");
      },
      true,
    );
    await step(
      "live.steam.buyOrders",
      async () => {
        const res = await client.live.steam.buyOrders({ market_hash_name: item });
        if (res.data === undefined) throw new Error("steam buy orders missing data");
      },
      true,
    );
    await step(
      "live.youpin.listings",
      async () => {
        const res = await client.live.youpin.listings({ market_hash_name: item });
        if (!Array.isArray(res.data.listings)) throw new Error("youpin listings missing rows");
      },
      true,
    );
  }
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
