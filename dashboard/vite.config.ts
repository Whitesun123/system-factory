import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  base: "/app/",
  plugins: [react()],
  build: { target: "es2023", chunkSizeWarningLimit: 1100, assetsInlineLimit: 0 },
  // development only: the Python server accepts only requests that name its own origin
  server: { host: "127.0.0.1", proxy: { "/api": { target: "http://127.0.0.1:8765", changeOrigin: true, headers: { origin: "http://127.0.0.1:8765" } } } },
  test: { environment: "jsdom", include: ["src/**/*.test.{ts,tsx}"], setupFiles: ["src/test-setup.ts"] },
});
