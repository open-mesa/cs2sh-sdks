import { Client, NotFoundError } from "@cs2sh/client";

async function main(): Promise<void> {
  const apiKey = process.env.CS2SH_API_KEY;
  if (!apiKey) {
    console.log("set CS2SH_API_KEY to run this example");
    return;
  }

  const client = new Client({ apiKey });
  // GET /v1/account charges nothing; it reports what this key can do.
  const account = await client.account();

  console.log(`plan ${account.plan}, ${account.key.type} key`);
  console.log(`  expires: ${account.key.expires_at ?? "never"}`);
  console.log(`  requests per second: ${account.limits.requests_per_second ?? "unlimited"}`);
  for (const [route, perMinute] of Object.entries(account.limits.live_requests_per_minute ?? {})) {
    console.log(`  live ${route}: ${perMinute} per minute`);
  }
  if (account.live_demo) {
    console.log(
      `  live demo calls left: ${account.live_demo.remaining} of ${account.live_demo.limit}`,
    );
  }

  const locked = account.endpoints.filter((endpoint) => !endpoint.available);
  console.log(`${account.endpoints.length - locked.length} endpoints available`);
  for (const endpoint of locked) {
    console.log(
      `  locked: ${endpoint.method} ${endpoint.path} (needs ${endpoint.plan ?? "a paid plan"})`,
    );
  }
}

main().catch((err) => {
  if (err instanceof NotFoundError) {
    console.log("GET /v1/account is not deployed on this server yet");
    return;
  }
  console.error(err);
  process.exitCode = 1;
});
