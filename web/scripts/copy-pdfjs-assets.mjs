// Copies the static assets pdf.js fetches at runtime (CMaps, standard fonts,
// wasm image decoders, ICC profiles) from the installed pdfjs-dist into
// public/pdfjs/, so they always match the installed version.
// Runs on postinstall, predev and prebuild. Output is git-ignored.
import { cpSync, existsSync, mkdirSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const pkgDir = dirname(require.resolve("pdfjs-dist/package.json"));
const outDir = join(root, "public", "pdfjs");

rmSync(outDir, { recursive: true, force: true });
mkdirSync(outDir, { recursive: true });

for (const dir of ["cmaps", "standard_fonts", "wasm", "iccs"]) {
  const src = join(pkgDir, dir);
  if (existsSync(src)) cpSync(src, join(outDir, dir), { recursive: true });
}

console.log(`pdf.js assets copied to ${outDir}`);
