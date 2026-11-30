import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import assert from "node:assert/strict";

import {
  buildCommands,
  detectPlanGated,
  makeRedactor,
  parseArgs,
  parseDotenv,
} from "./run-live-e2e.mjs";

test("parseDotenv extracts quoted CS2SH_API_KEY without printing it", () => {
  const dir = mkdtempSync(join(tmpdir(), "cs2sh-e2e-"));
  try {
    const path = join(dir, ".env");
    writeFileSync(path, "OTHER=x\nCS2SH_API_KEY=\"cs2_secret_value\"\n");
    assert.equal(parseDotenv(path).CS2SH_API_KEY, "cs2_secret_value");
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("redactor removes exact keys and key-like tokens", () => {
  const redact = makeRedactor("cs2_exact_secret");
  const out = redact("key=cs2_exact_secret demo_abcdefghijklmnopqrstuvwxyz");
  assert.equal(out.includes("cs2_exact_secret"), false);
  assert.equal(out.includes("demo_abcdefghijklmnopqrstuvwxyz"), false);
});

test("plan-gated output is classified", () => {
  assert.equal(detectPlanGated("history endpoints need a Scale/Enterprise key"), true);
  assert.equal(detectPlanGated("ok prices.latest filtered"), false);
});

test("dry run command matrix can be scoped to one sdk", () => {
  const opts = parseArgs(["--profile=examples-only", "--sdk=go", "--dry-run"]);
  const commands = buildCommands(opts, "/tmp/run");
  assert.equal(commands.every((c) => c.sdk === "go"), true);
  assert.equal(commands.length, 11); // one per Go example program
});
