import { type Server, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { gzipSync } from "node:zlib";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { Client, TransportError } from "../src/index.js";

/**
 * A real socket and the platform fetch, so decompression is the runtime's,
 * not a mock's. `/good` sends a gzipped JSON body; `/bad` sends bytes that
 * claim to be gzip and are not.
 */
let server: Server;
let baseUrl: string;
let hits = 0;
let truncatedHits = 0;
const seenEncodings: string[] = [];

beforeAll(async () => {
  server = createServer((req, res) => {
    hits += 1;
    seenEncodings.push(String(req.headers["accept-encoding"]));
    const headers = { "Content-Type": "application/json", "Content-Encoding": "gzip" };
    if (req.url === "/v1/fx") {
      res.writeHead(200, { ...headers, "X-Request-ID": "gz-1" });
      res.end(gzipSync(JSON.stringify({ base: "USD", rates: { EUR: 0.9 } })));
      return;
    }
    if (req.url === "/v1/account") {
      // The first attempt drops the connection halfway through the body.
      truncatedHits += 1;
      const body = gzipSync(JSON.stringify({ plan: "scale", pad: "x".repeat(50_000) }));
      res.writeHead(200, { ...headers, "Content-Length": String(body.length) });
      if (truncatedHits === 1) {
        res.write(body.subarray(0, 64));
        setTimeout(() => res.socket?.destroy(), 20);
        return;
      }
      res.end(body);
      return;
    }
    res.writeHead(200, headers);
    res.end(Buffer.from("this is not gzip at all"));
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

afterAll(async () => {
  await new Promise<void>((resolve) => server.close(() => resolve()));
});

describe("gzip over a real socket", () => {
  it("requests gzip and decompresses a 2xx body", async () => {
    const client = new Client({ apiKey: "k", baseUrl });

    const res = await client.fx();

    expect(res).toEqual({ base: "USD", rates: { EUR: 0.9 } });
    expect(res.meta.requestId).toBe("gz-1");
    expect(seenEncodings.at(-1)).toBe("gzip");
  });

  it("a connection lost while reading a 2xx body is retried (R14)", async () => {
    const sleeps: number[] = [];
    const client = new Client({
      apiKey: "k",
      baseUrl,
      sleep: async (ms) => {
        sleeps.push(ms);
      },
    });

    const res = await client.account();

    expect(res.plan).toBe("scale");
    expect(truncatedHits).toBe(2);
    expect(sleeps).toHaveLength(1);
  });

  it("a corrupt gzip body is a TransportError and is not retried", async () => {
    const client = new Client({ apiKey: "k", baseUrl, maxRetries: 2 });
    const before = hits;

    const err = await client.liquidity.items().then(
      () => "resolved",
      (e) => e,
    );

    expect(err).toBeInstanceOf(TransportError);
    expect((err as TransportError).status).toBe(200);
    expect(hits - before).toBe(1);
  });
});
