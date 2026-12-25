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

// The build drops the licence texts of the libraries, and those licences ask for the text in every copy.
const licenceTexts = {
  name: "licence-texts",
  writeBundle() {
    const texts = ["react", "react-dom", "scheduler"].map((name) => {
      const { version } = JSON.parse(readFileSync(`node_modules/${name}/package.json`, "utf8"));
      return `${name} ${version}\n\n${readFileSync(`node_modules/${name}/LICENSE`, "utf8").replaceAll("\r\n", "\n").trim()}\n`;
    });
    writeFileSync("../site/assets/THIRD_PARTY_LICENSES.txt", "app.js contains these libraries.\n\n" + texts.join("\n----------\n\n"));
  },
};

// The page is built into site/, next to the recorded runs in site/replay/. Relative links let it
// work in any folder of a web host.
export default defineConfig({
  plugins: [react(), sourceStamp, licenceTexts],
  base: "./",
  build: { outDir: "../site", emptyOutDir: false, modulePreload: { polyfill: false }, rollupOptions: { output: {
    entryFileNames: "assets/app.js", assetFileNames: "assets/app.[ext]", chunkFileNames: "assets/[name].js" } } },
  server: { proxy: { "/api": "http://127.0.0.1:8100", "/files": "http://127.0.0.1:8100" } },
});
