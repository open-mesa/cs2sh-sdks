import { defineConfig } from "tsup";

export default defineConfig({
  entry: ["src/index.ts"],
  format: ["esm", "cjs"], // → dist/index.js + dist/index.cjs
  dts: true, // → dist/index.d.ts + dist/index.d.cts
  sourcemap: true,
  clean: true,
  treeshake: true,
  splitting: false,
  minify: false,
  target: "es2021", // Node 18 baseline
  outDir: "dist",
});
