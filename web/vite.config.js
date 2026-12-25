import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The page is built into site/, next to the recorded runs in site/replay/. Relative links let it
// work in any folder of a web host.
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: { outDir: "../site", emptyOutDir: false, assetsDir: "assets", rollupOptions: { output: {
    entryFileNames: "assets/app.js", assetFileNames: "assets/app.[ext]", chunkFileNames: "assets/[name].js" } } },
  server: { proxy: { "/api": "http://127.0.0.1:8100", "/files": "http://127.0.0.1:8100" } },
});
