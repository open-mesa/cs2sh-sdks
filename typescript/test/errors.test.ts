import { afterEach, describe, expect, it, vi } from "vitest";
import {
  AuthenticationError,
  Client,
  Cs2shError,
  type LatestPricesResponse,
  NotFoundError,
  PermissionDeniedError,
  RateLimitError,
  ServerError,
  TransportError,
  UsageError,
  ValidationError,
} from "../src/index.js";
import { createMockFetch, error, json, spec } from "./support/mockFetch.js";

const ITEMS = ["AWP | Asiimov (Field-Tested)"];

/** A client whose retries are disabled so error responses surface immediately. */
function makeClient() {
  const mock = createMockFetch();
  const client = new Client({ apiKey: "cs2_test", fetch: mock.fetch, maxRetries: 0 });
  return { mock, client };
}

async function catchError(p: Promise<unknown>): Promise<Cs2shError> {
  return (await p.then(
    () => {
      throw new Error("expected the call to reject");
    },
    (e) => e,
  )) as Cs2shError;
}

describe("HTTP error mapping", () => {
  it("maps 401 -> AuthenticationError with code, message, requestId, details", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(401, {
        error: "unauthorized",
        message: "invalid or expired API key",
        request_id: "req-401",
        details: { reason: "revoked" },
      }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(AuthenticationError);
    expect(err).toBeInstanceOf(Cs2shError);
    expect(err).toBeInstanceOf(Error);
    expect(err.name).toBe("AuthenticationError");
    expect(err.status).toBe(401);
    expect(err.code).toBe("unauthorized");
    expect(err.message).toContain("invalid or expired API key");
    expect(err.requestId).toBe("req-401");
    expect(err.details).toEqual({ reason: "revoked" });
  });

  it("maps 403 -> PermissionDeniedError carrying the plan-gating message", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(403, {
        error: "forbidden",
        message:
          "Your plan only has access to latest endpoints. Upgrade to Scale for full API access.",
        details: null,
      }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(PermissionDeniedError);
    expect(err.status).toBe(403);
    expect(err.code).toBe("forbidden");
    expect(err.message).toContain("Upgrade to Scale");
  });

  it("maps 400 -> ValidationError with details", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(400, {
        error: "validation_error",
        message: "max 100 items per request",
        details: { field: "items", max: 100, got: 250 },
      }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(ValidationError);
    expect(err.status).toBe(400);
    expect(err.code).toBe("validation_error");
    expect(err.details).toEqual({ field: "items", max: 100, got: 250 });
  });

  it("maps 429 -> RateLimitError", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(429, {
        error: "rate_limited",
        message: "rate limited",
      }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(RateLimitError);
    expect(err.status).toBe(429);
    expect(err.code).toBe("rate_limited");
    expect(mock.calls).toHaveLength(1); // no retries (maxRetries 0)
  });

  it("maps 404 -> NotFoundError", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(404, {
        error: "not_found",
        message: "no requested items found in latest cache; try /history",
      }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(NotFoundError);
    expect(err.status).toBe(404);
    expect(err.code).toBe("not_found");
  });

  it("falls back to the X-Request-ID header when the body omits request_id", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(
        401,
        { error: "unauthorized", message: "invalid or expired API key" },
        { "X-Request-ID": "hdr-req-id" },
      ),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err.requestId).toBe("hdr-req-id");
  });

  it("prefers the body request_id over the header", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(401, { error: "unauthorized", request_id: "body-id" }, { "X-Request-ID": "hdr-id" }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err.requestId).toBe("body-id");
  });

  it("surfaces the server message verbatim (no redundant code prefix)", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(403, {
        error: "forbidden",
        message:
          "Your plan only has access to latest endpoints. Upgrade to Scale for full API access.",
      }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    // message is exactly the server message, NOT "forbidden: Your plan ...".
    expect(err.message).toBe(
      "Your plan only has access to latest endpoints. Upgrade to Scale for full API access.",
    );
    expect(err.message.startsWith("forbidden:")).toBe(false);
    expect(err.code).toBe("forbidden");
  });

  it.each([500, 502, 503, 504, 507])("maps %i -> ServerError (open code set)", async (status) => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(status, { error: "totally_made_up_code", message: "something exploded" }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(ServerError);
    expect(err).toBeInstanceOf(Cs2shError);
    expect(err.name).toBe("ServerError");
    expect(err.status).toBe(status);
    expect(err.code).toBe("totally_made_up_code");
  });

  it.each([405, 408, 409, 413])("maps %i to the base Cs2shError", async (status) => {
    const { mock, client } = makeClient();
    mock.on("POST", "/v1/prices/latest", error(status, { error: "method_not_allowed" }));

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    for (const cls of [
      AuthenticationError,
      PermissionDeniedError,
      ValidationError,
      RateLimitError,
      NotFoundError,
      ServerError,
      TransportError,
    ]) {
      expect(err).not.toBeInstanceOf(cls);
    }
    expect(err.name).toBe("Cs2shError");
    expect(err.status).toBe(status);
  });

  it("leaves code undefined and uses the status text when the body is not an envelope", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      spec({ status: 502, rawBody: "<html>bad gateway</html>" }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(ServerError);
    expect(err.code).toBeUndefined();
    expect(err.message).toBe("Bad Gateway");
    expect(err.details).toBeUndefined();
  });
});

describe("parsed error details", () => {
  it("reads details.code, details.field, and details.allowed_values", async () => {
    const { mock, client } = makeClient();
    const details = {
      code: "unsupported_field",
      field: "colour",
      allowed_values: ["market_hash_name", "cursor"],
    };
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(400, { error: "validation_error", message: "Unsupported field: colour", details }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err.detailsCode).toBe("unsupported_field");
    expect(err.field).toBe("colour");
    expect(err.allowedValues).toEqual(["market_hash_name", "cursor"]);
    expect(err.details).toEqual(details);
    expect(err.retryAfter).toBeUndefined();
  });

  it("reads the older details.allowed list as allowedValues", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/history",
      error(400, {
        error: "validation_error",
        message: "invalid interval",
        details: { field: "interval", allowed: ["5m", "30m", "1h", "1d"], got: "2h" },
      }),
    );

    const err = await catchError(client.prices.history({ items: ITEMS, start: "2026-11-01" }));

    expect(err.detailsCode).toBeUndefined();
    expect(err.field).toBe("interval");
    expect(err.allowedValues).toEqual(["5m", "30m", "1h", "1d"]);
  });

  it("leaves parsed fields undefined for details of another shape", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(400, { error: "validation_error", details: { field: 3, allowed_values: [1, 2] } }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err.field).toBeUndefined();
    expect(err.allowedValues).toBeUndefined();
  });

  it("carries Retry-After as retryAfter seconds", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      error(429, { error: "rate_limited", message: "rate limited" }, { "Retry-After": "1" }),
    );

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(RateLimitError);
    expect(err.retryAfter).toBe(1);
  });
});

describe("non-HTTP errors share the base shape", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("a network failure is a TransportError with no code and no status", async () => {
    const { mock, client } = makeClient();
    mock.queue(spec({ throw: new TypeError("fetch failed") }));

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(TransportError);
    expect(err).toBeInstanceOf(Cs2shError);
    expect(err.name).toBe("TransportError");
    expect(err.code).toBeUndefined();
    expect(err.status).toBeUndefined();
    expect(err.requestId).toBeUndefined();
  });

  it("an unparseable 2xx keeps its status and request id", async () => {
    const { mock, client } = makeClient();
    mock.queue(spec({ status: 200, rawBody: "{oops", headers: { "X-Request-ID": "req-bad" } }));

    const err = await catchError(client.prices.latest({ items: ITEMS }));

    expect(err).toBeInstanceOf(TransportError);
    expect(err.message).toBe("response body is not JSON");
    expect(err.status).toBe(200);
    expect(err.requestId).toBe("req-bad");
    expect(err.cause).toBeInstanceOf(SyntaxError);
  });

  it("a 2xx JSON body that is not an object is a TransportError", async () => {
    for (const rawBody of ["null", "[1,2]", '"text"', "42"]) {
      const { mock, client } = makeClient();
      mock.queue(spec({ status: 200, rawBody }));

      const err = await catchError(client.prices.latest({ items: ITEMS }));

      expect(err).toBeInstanceOf(TransportError);
      expect(err.message).toBe("response body is not a JSON object");
    }
  });

  it("client-side guards raise UsageError with no code and no status, before any fetch", async () => {
    vi.stubEnv("CS2SH_API_KEY", "");
    const { mock, client } = makeClient();
    const keyless = new Client({ fetch: mock.fetch });

    for (const p of [
      client.prices.latest({ items: [" "] }),
      keyless.fx(),
      client.live.follow({ path: "/v1/prices/latest", body: {} }),
      client.live.follow({ path: "constructor", body: {} }),
    ]) {
      const err = await catchError(p);
      expect(err).toBeInstanceOf(UsageError);
      expect(err).toBeInstanceOf(Cs2shError);
      expect(err.name).toBe("UsageError");
      expect(err.code).toBeUndefined();
      expect(err.status).toBeUndefined();
    }
    expect(mock.calls).toHaveLength(0);
  });
});

describe("partial success", () => {
  it("does NOT throw on a 200 with a non-empty errors[] and exposes them", async () => {
    const { mock, client } = makeClient();
    mock.on(
      "POST",
      "/v1/prices/latest",
      json({
        response_time: "2026-02-28T18:36:58Z",
        currency: "USD",
        items: {
          "AWP | Asiimov (Field-Tested)": { market_hash_name: "AWP | Asiimov (Field-Tested)" },
        },
        errors: [
          {
            item: "Not A Real Item",
            code: "unknown_item",
            message: "item not found in item mapping",
          },
        ],
      }),
    );

    const res = (await client.prices.latest({
      items: ["AWP | Asiimov (Field-Tested)", "Not A Real Item"],
    })) as LatestPricesResponse;

    expect(res.items["AWP | Asiimov (Field-Tested)"]).toBeDefined();
    expect(res.errors).toHaveLength(1);
    expect(res.errors?.[0]).toEqual({
      item: "Not A Real Item",
      code: "unknown_item",
      message: "item not found in item mapping",
    });
  });
});
