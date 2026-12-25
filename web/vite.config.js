import { createHash } from "node:crypto";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Writes down which source the built page came from. tests/test_results.py compares it, so an
// old build cannot be committed by mistake.
const sourceStamp = {
  name: "source-stamp",
  writeBundle() {
    const files = ["index.html", "package-lock.json", ...readdirSync("src").filter((f) => !f.includes(".test.")).map((f) => `src/${f}`)].sort();
    const hash = createHash("sha256");
    for (const f of files) hash.update(f + "\n" + readFileSync(f, "utf8").replaceAll("\r\n", "\n"));
    writeFileSync("../site/assets/source.txt", hash.digest("hex") + "\n");
  },
};

// The page is built into site/, next to the recorded runs in site/replay/. Relative links let it
// work in any folder of a web host.
export default defineConfig({
  plugins: [react(), sourceStamp],
  base: "./",
  build: { outDir: "../site", emptyOutDir: false, rollupOptions: { output: {
    entryFileNames: "assets/app.js", assetFileNames: "assets/app.[ext]", chunkFileNames: "assets/[name].js" } } },
  server: { proxy: { "/api": "http://127.0.0.1:8100", "/files": "http://127.0.0.1:8100" } },
});
