#!/usr/bin/env node
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const SDK_ROOT = resolve(SCRIPT_DIR, "..");
const DEFAULT_TIMEOUT_MS = 10 * 60 * 1000;

const EXAMPLE_TIMEOUT_MS = 5 * 60 * 1000;
const LARGE_DUMP_TIMEOUT_MS = 20 * 60 * 1000;
const STATIC_TIMEOUT_MS = 15 * 60 * 1000;

const TS_DIR = resolve(SDK_ROOT, "typescript");
const PY_DIR = resolve(SDK_ROOT, "python");
const GO_DIR = resolve(SDK_ROOT, "go");

const sdkDirs = {
  typescript: TS_DIR,
  python: PY_DIR,
  go: GO_DIR,
};

const planGatedPatterns = [
  /requires? the scale/i,
  /needs? a scale/i,
  /need a scale/i,
  /scale\/enterprise/i,
  /scale or enterprise/i,
  /http 403/i,
  /\b403\b.*forbidden/i,
  /forbidden/i,
];

export function parseArgs(argv) {
  const opts = {
    profile: "comprehensive",
    envFile: null,
    sdk: ["typescript", "python", "go"],
    dryRun: false,
    open: false,
    skipStatic: false,
    skipExamples: false,
    skipLiveProbes: false,
    allowPlanGated: false,
    timeoutMs: DEFAULT_TIMEOUT_MS,
  };

  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--dry-run") opts.dryRun = true;
    else if (arg === "--open") opts.open = true;
    else if (arg === "--skip-static") opts.skipStatic = true;
    else if (arg === "--skip-examples") opts.skipExamples = true;
    else if (arg === "--skip-live-probes") opts.skipLiveProbes = true;
    else if (arg === "--allow-plan-gated") opts.allowPlanGated = true;
    else if (arg === "--profile") opts.profile = argv[++i] ?? "";
    else if (arg === "--env-file") opts.envFile = resolve(argv[++i] ?? "");
    else if (arg === "--sdk") {
      opts.sdk = (argv[++i] ?? "")
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
    } else if (arg === "--timeout-ms") {
      opts.timeoutMs = Number(argv[++i] ?? "");
    }
    else if (arg.startsWith("--profile=")) opts.profile = arg.slice("--profile=".length);
    else if (arg.startsWith("--env-file=")) opts.envFile = resolve(arg.slice("--env-file=".length));
    else if (arg.startsWith("--sdk=")) {
      opts.sdk = arg
        .slice("--sdk=".length)
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
    } else if (arg.startsWith("--timeout-ms=")) {
      opts.timeoutMs = Number(arg.slice("--timeout-ms=".length));
    } else {
      throw new Error(`unknown option: ${arg}`);
    }
  }

  if (!["comprehensive", "smoke", "examples-only", "checks-only"].includes(opts.profile)) {
    throw new Error(`unknown profile: ${opts.profile}`);
  }
  for (const sdk of opts.sdk) {
    if (!sdkDirs[sdk]) throw new Error(`unknown sdk: ${sdk}`);
  }
  if (!Number.isFinite(opts.timeoutMs) || opts.timeoutMs <= 0) {
    throw new Error("--timeout-ms must be a positive number");
  }
  return opts;
}

/** Where the API key comes from: `--env-file`, else the CS2SH_API_KEY environment variable. */
export function keySource(opts) {
  return opts.envFile ? `env file ${relative(SDK_ROOT, opts.envFile)}` : "CS2SH_API_KEY environment variable";
}

export function parseDotenv(path) {
  const values = {};
  const raw = readFileSync(path, "utf8");
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const match = trimmed.match(/^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!match) continue;
    let value = match[2] ?? "";
    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1);
    } else {
      const hash = value.indexOf(" #");
      if (hash >= 0) value = value.slice(0, hash);
      value = value.trim();
    }
    values[match[1]] = value.replace(/\\n/g, "\n");
  }
  return values;
}

export function makeRedactor(secret) {
  const exact = secret ? new RegExp(escapeRegExp(secret), "g") : null;
  return (text) => {
    let out = String(text ?? "");
    if (exact) out = out.replace(exact, "[redacted-api-key]");
    out = out.replace(/\b(?:cs2|demo)_[A-Za-z0-9._:-]{8,}\b/g, "[redacted-api-key]");
    return out;
  };
}

function escapeRegExp(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function detectPlanGated(text) {
  return planGatedPatterns.some((rx) => rx.test(text));
}

function ensureDir(path) {
  mkdirSync(path, { recursive: true });
}

function commandSpec(id, sdk, phase, cwd, cmd, args, extra = {}) {
  return {
    id,
    sdk,
    phase,
    cwd,
    cmd,
    args,
    timeoutMs: extra.timeoutMs ?? DEFAULT_TIMEOUT_MS,
    env: extra.env ?? {},
    allowFailure: extra.allowFailure ?? false,
    planGatedPossible: extra.planGatedPossible ?? false,
    artifactDir: extra.artifactDir,
  };
}

function staticCommands(selected) {
  const commands = [];
  if (selected.includes("typescript")) {
    commands.push(
      commandSpec("typescript:test", "typescript", "static", TS_DIR, "npm", ["test"], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec("typescript:lint", "typescript", "static", TS_DIR, "npm", ["run", "lint"], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec("typescript:typecheck", "typescript", "static", TS_DIR, "npm", ["run", "typecheck"], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec(
        "typescript:examples-check",
        "typescript",
        "static",
        TS_DIR,
        "npm",
        ["run", "examples:check"],
        { timeoutMs: STATIC_TIMEOUT_MS },
      ),
      commandSpec("typescript:e2e-check", "typescript", "static", TS_DIR, "npm", ["run", "e2e:check"], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec("typescript:build", "typescript", "static", TS_DIR, "npm", ["run", "build"], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec("typescript:pack", "typescript", "static", TS_DIR, "npm", ["pack", "--dry-run"], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
    );
  }
  if (selected.includes("python")) {
    commands.push(
      commandSpec("python:pytest", "python", "static", PY_DIR, "uv", ["run", "pytest"], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec("python:ruff", "python", "static", PY_DIR, "uv", ["run", "ruff", "check", "."], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec("python:mypy", "python", "static", PY_DIR, "uv", ["run", "mypy"], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec(
        "python:build",
        "python",
        "static",
        PY_DIR,
        "uv",
        ["run", "--with", "build", "python", "-m", "build", "--sdist", "--wheel"],
        { timeoutMs: STATIC_TIMEOUT_MS },
      ),
    );
  }
  if (selected.includes("go")) {
    commands.push(
      commandSpec("go:test", "go", "static", GO_DIR, "go", ["test", "-race", "-shuffle=on", "./..."], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec("go:vet", "go", "static", GO_DIR, "go", ["vet", "./..."], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec("go:gofmt", "go", "static", GO_DIR, "gofmt", ["-l", "."], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
      commandSpec("go:list", "go", "static", GO_DIR, "go", ["list", "./..."], {
        timeoutMs: STATIC_TIMEOUT_MS,
      }),
    );
  }
  return commands;
}

function liveProbeCommands(selected, runDir, profile) {
  const large = profile === "comprehensive" ? "1" : "0";
  const chunk = profile === "comprehensive" ? "1" : "0";
  const commonEnv = { CS2SH_E2E_LARGE_DUMPS: large, CS2SH_E2E_CHUNKING: chunk };
  const commands = [];
  if (selected.includes("typescript")) {
    commands.push(
      commandSpec(
        "typescript:live-probe",
        "typescript",
        "live-probe",
        TS_DIR,
        "npm",
        ["exec", "--", "tsx", "e2e/live_e2e.ts"],
        {
          timeoutMs: LARGE_DUMP_TIMEOUT_MS,
          env: commonEnv,
          planGatedPossible: true,
          artifactDir: join(runDir, "typescript", "live-probe"),
        },
      ),
    );
  }
  if (selected.includes("python")) {
    commands.push(
      commandSpec("python:live-probe", "python", "live-probe", PY_DIR, "uv", ["run", "python", "e2e/live_e2e.py"], {
        timeoutMs: LARGE_DUMP_TIMEOUT_MS,
        env: commonEnv,
        planGatedPossible: true,
        artifactDir: join(runDir, "python", "live-probe"),
      }),
    );
  }
  if (selected.includes("go")) {
    commands.push(
      commandSpec("go:live-probe", "go", "live-probe", GO_DIR, "go", ["run", "./e2e/live_e2e"], {
        timeoutMs: LARGE_DUMP_TIMEOUT_MS,
        env: commonEnv,
        planGatedPossible: true,
        artifactDir: join(runDir, "go", "live-probe"),
      }),
    );
  }
  return commands;
}

const examples = [
  "quickstart",
  "doppler_phases",
  "price_history_export",
  "archive_sales",
  "liquidity",
  "orderbook_depth",
  "price_watch",
  "schema_export",
  // Unreleased routes: each prints "not deployed" and exits 0 on a 404.
  "account",
  "sales_pages",
  "live_follow",
];

function exampleCommands(selected, runDir) {
  const commands = [];
  for (const sdk of selected) {
    for (const name of examples) {
      const artifactDir = join(runDir, sdk, "examples", name);
      const env = {
        CS2SH_EXAMPLE_OUTPUT_DIR: artifactDir,
        CS2SH_WATCH_ITERATIONS: name === "price_watch" ? "1" : "",
      };
      if (sdk === "typescript") {
        env.CS2SH_WATCH_INTERVAL = "1";
        commands.push(
          commandSpec(
            `typescript:example:${name}`,
            sdk,
            "example",
            TS_DIR,
            "npm",
            ["exec", "--", "tsx", `examples/${name}.ts`],
            { timeoutMs: EXAMPLE_TIMEOUT_MS, env, planGatedPossible: true, artifactDir },
          ),
        );
      } else if (sdk === "python") {
        env.CS2SH_WATCH_INTERVAL = "1";
        commands.push(
          commandSpec(
            `python:example:${name}`,
            sdk,
            "example",
            PY_DIR,
            "uv",
            ["run", "python", `examples/${name}.py`],
            { timeoutMs: EXAMPLE_TIMEOUT_MS, env, planGatedPossible: true, artifactDir },
          ),
        );
      } else if (sdk === "go") {
        env.CS2SH_WATCH_INTERVAL = "1s";
        commands.push(
          commandSpec(
            `go:example:${name}`,
            sdk,
            "example",
            GO_DIR,
            "go",
            ["run", `./examples/${name}`],
            { timeoutMs: EXAMPLE_TIMEOUT_MS, env, planGatedPossible: true, artifactDir },
          ),
        );
      }
    }
  }

  return commands;
}

export function buildCommands(opts, runDir) {
  if (opts.profile === "checks-only") {
    return staticCommands(opts.sdk);
  }
  if (opts.profile === "examples-only") {
    return exampleCommands(opts.sdk, runDir);
  }
  return [
    ...(opts.skipStatic ? [] : staticCommands(opts.sdk)),
    ...(opts.skipLiveProbes ? [] : liveProbeCommands(opts.sdk, runDir, opts.profile)),
    ...(opts.skipExamples ? [] : exampleCommands(opts.sdk, runDir)),
  ];
}

async function runCommand(spec, env, redactor, opts) {
  const startedAt = new Date();
  const stdoutPath = spec.artifactDir ? join(spec.artifactDir, "stdout.log") : null;
  const stderrPath = spec.artifactDir ? join(spec.artifactDir, "stderr.log") : null;
  if (spec.artifactDir) ensureDir(spec.artifactDir);

  if (opts.dryRun) {
    return {
      ...spec,
      status: "dry-run",
      exitCode: 0,
      durationMs: 0,
      stdout: "",
      stderr: "",
      startedAt: startedAt.toISOString(),
      endedAt: new Date().toISOString(),
    };
  }

  return new Promise((resolvePromise) => {
    let stdout = "";
    let stderr = "";
    let timedOut = false;
    const child = spawn(spec.cmd, spec.args, {
      cwd: spec.cwd,
      env: {
        ...process.env,
        ...env,
        ...spec.env,
      },
      stdio: ["ignore", "pipe", "pipe"],
    });

    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGTERM");
      setTimeout(() => child.kill("SIGKILL"), 3000).unref();
    }, spec.timeoutMs);

    child.stdout.on("data", (chunk) => {
      stdout += redactor(chunk.toString());
    });
    child.stderr.on("data", (chunk) => {
      stderr += redactor(chunk.toString());
    });

    child.on("close", (code, signal) => {
      clearTimeout(timer);
      const endedAt = new Date();
      const combined = `${stdout}\n${stderr}`;
      const planGated = spec.planGatedPossible && detectPlanGated(combined);
      let status = "passed";
      if (timedOut) status = "timed out";
      else if (code !== 0) status = "failed";
      else if (planGated && !opts.allowPlanGated) status = "failed";
      else if (planGated && opts.allowPlanGated) status = "plan gated";

      if (stdoutPath) writeFileSync(stdoutPath, stdout);
      if (stderrPath) writeFileSync(stderrPath, stderr);

      resolvePromise({
        ...spec,
        args: spec.args,
        cwd: relative(SDK_ROOT, spec.cwd) || ".",
        artifactDir: spec.artifactDir ? relative(SDK_ROOT, spec.artifactDir) : undefined,
        stdoutPath: stdoutPath ? relative(SDK_ROOT, stdoutPath) : undefined,
        stderrPath: stderrPath ? relative(SDK_ROOT, stderrPath) : undefined,
        status,
        exitCode: code,
        signal,
        timedOut,
        planGated,
        durationMs: endedAt.getTime() - startedAt.getTime(),
        startedAt: startedAt.toISOString(),
        endedAt: endedAt.toISOString(),
        stdoutTail: tail(stdout),
        stderrTail: tail(stderr),
      });
    });
  });
}

function tail(text, max = 4000) {
  return text.length <= max ? text : text.slice(text.length - max);
}

function mdEscape(s) {
  return String(s).replaceAll("|", "\\|").replaceAll("\n", " ");
}

function writeReports(runDir, opts, results) {
  const failed = results.filter((r) => r.status === "failed" || r.status === "timed out");
  const passed = results.filter((r) => r.status === "passed").length;
  const gated = results.filter((r) => r.status === "plan gated").length;
  const dry = results.filter((r) => r.status === "dry-run").length;

  const summary = [
    "# cs2.sh sdk live e2e",
    "",
    `- profile: \`${opts.profile}\``,
    `- sdk: \`${opts.sdk.join(",")}\``,
    `- key from: \`${keySource(opts)}\``,
    `- result: ${failed.length ? "failed" : "passed"}`,
    `- passed: ${passed}`,
    `- plan gated: ${gated}`,
    `- dry run: ${dry}`,
    `- failed: ${failed.length}`,
    "",
    "| status | sdk | phase | id | duration |",
    "| --- | --- | --- | --- | ---: |",
    ...results.map(
      (r) =>
        `| ${mdEscape(r.status)} | ${mdEscape(r.sdk)} | ${mdEscape(r.phase)} | ${mdEscape(r.id)} | ${Math.round(
          r.durationMs / 1000,
        )}s |`,
    ),
    "",
  ].join("\n");

  const json = {
    profile: opts.profile,
    sdk: opts.sdk,
    keySource: keySource(opts),
    allowPlanGated: opts.allowPlanGated,
    generatedAt: new Date().toISOString(),
    totals: { passed, gated, dryRun: dry, failed: failed.length, total: results.length },
    results,
  };

  writeFileSync(join(runDir, "summary.md"), summary);
  writeFileSync(join(runDir, "results.json"), JSON.stringify(json, null, 2));
  writeFileSync(
    join(runDir, "summary.html"),
    `<!doctype html><meta charset="utf-8"><title>cs2.sh sdk live e2e</title><style>body{font:14px system-ui;margin:32px}table{border-collapse:collapse}td,th{border:1px solid #ddd;padding:6px 8px}code{background:#f5f5f5;padding:2px 4px}</style><pre>${escapeHtml(
      summary,
    )}</pre>`,
  );
}

function escapeHtml(s) {
  return s.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  let apiKey = process.env.CS2SH_API_KEY;
  if (opts.envFile) {
    if (!existsSync(opts.envFile)) throw new Error(`env file not found: ${opts.envFile}`);
    apiKey = parseDotenv(opts.envFile).CS2SH_API_KEY;
  }
  if (!apiKey) throw new Error(`CS2SH_API_KEY not found in ${keySource(opts)}`);

  const redactor = makeRedactor(apiKey);
  const stamp = new Date().toISOString().replace(/[:.]/g, "-");
  const runDir = resolve(SDK_ROOT, ".e2e-runs", stamp);
  ensureDir(runDir);

  const env = {
    CS2SH_API_KEY: apiKey,
    CS2SH_ALLOW_PLAN_GATED: opts.allowPlanGated ? "1" : "0",
  };
  const commands = buildCommands(opts, runDir);
  console.log(`cs2.sh sdk e2e: ${commands.length} commands -> ${relative(SDK_ROOT, runDir)}`);

  const results = [];
  for (const spec of commands) {
    const rendered = `${spec.cmd} ${spec.args.join(" ")}`;
    console.log(`[${spec.id}] ${rendered}`);
    const result = await runCommand(spec, env, redactor, opts);
    results.push(result);
    console.log(`[${spec.id}] ${result.status} (${Math.round(result.durationMs / 1000)}s)`);
  }

  writeReports(runDir, opts, results);
  const html = join(runDir, "summary.html");
  if (opts.open && process.platform === "darwin" && !opts.dryRun) {
    spawn("open", [html], { detached: true, stdio: "ignore" }).unref();
  }

  const failed = results.filter((r) => r.status === "failed" || r.status === "timed out");
  console.log(`summary: ${relative(SDK_ROOT, join(runDir, "summary.md"))}`);
  if (failed.length) process.exitCode = 1;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(`cs2.sh sdk e2e failed: ${err.message}`);
    process.exitCode = 1;
  });
}
