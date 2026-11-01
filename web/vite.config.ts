// Vite config: dev server proxies /api to the Python backend; build output goes into the Python package.
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8765" } },
  build: { outDir: "../src/backtest_lab/api/static", emptyOutDir: true },
});
