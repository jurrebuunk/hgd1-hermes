/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// board.py serves dist/. For frontend work run board.py on :8080 (AGENTS,
// AGENT_URL and KANBAN_READ_TOKEN pointing at reachable agents), then
// `npm run dev`: it proxies the API there.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", emptyOutDir: true },
  server: { proxy: { "/api": "http://127.0.0.1:8080" } },
  // `npm test`: the page against a fake board.py, in jsdom.
  test: { environment: "jsdom", setupFiles: ["src/test-setup.ts"] },
});