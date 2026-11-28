import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vite";

// `npm run dev` serves the UI with hot reload and sends API calls to `rie serve` on port 7317.
export default defineConfig({
  plugins: [svelte()],
  server: { proxy: { "/api": "http://127.0.0.1:7317" } },
  // Three pages: folders & culling, Phase 2's review page, and Phase 3's taste & trust page.
  build: {
    outDir: "dist",
    emptyOutDir: true,
    target: "es2022",
    rollupOptions: { input: { main: "index.html", review: "review.html", taste: "taste.html" } },
  },
});
