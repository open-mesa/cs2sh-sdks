import { Client, NotFoundError } from "@cs2sh/client";

const ITEM = "AK-47 | Redline (Field-Tested)";

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const client = new Client({ apiKey });

  // A structured live call: the SDK sends raw_response:false and returns typed rows.
  const listings = await client.live.csfloat.listings({
    market_hash_name: ITEM,
    sort: { field: "price", direction: "asc" },
  });
  console.log(`${listings.data.listings.length} listings from ${listings.market}`);
  for (const listing of listings.data.listings.slice(0, 3)) {
    console.log(`  ${listing.id}  ${listing.price ?? "-"} ${listing.currency ?? ""}`);
  }

  // Each row carries ready-made follow-up queries; live.follow sends one and
  // returns the structured response for that path.
  const first = listings.data.listings.find((listing) => listing.detail_query);
  if (first?.detail_query) {
    // The path is only known at run time, so the result is any live response;
    // `data` tells a data response from an options one.
    const detail = await client.live.follow(first.detail_query);
    if ("data" in detail) {
      console.log(`detail for ${first.id}: ${JSON.stringify(detail.data).slice(0, 120)}...`);
    }
  }

  // Options list the choices for one request field; each choice is a query to follow.
  const options = await client.live.csfloat.listingsOptions({ field: "listing_type" });
  for (const option of options.options) {
    console.log(`  option ${option.label}: POST ${option.query.path}`);
  }
}

main().catch((err) => {
  if (err instanceof NotFoundError) {
    console.log("the live routes are not deployed on this server yet");
    return;
  }
  console.error(err);
  process.exitCode = 1;
});
