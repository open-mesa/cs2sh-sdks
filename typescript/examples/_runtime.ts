import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

export function outputPath(filename: string): string {
  const dir = process.env.CS2SH_EXAMPLE_OUTPUT_DIR;
  if (!dir) return resolve(process.cwd(), filename);
  mkdirSync(dir, { recursive: true });
  return resolve(dir, filename);
}

export function watchIterations(): number | null {
  const raw = process.env.CS2SH_WATCH_ITERATIONS;
  if (!raw) return null;
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : null;
}
