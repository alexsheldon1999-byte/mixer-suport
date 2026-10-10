import path from "node:path";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// FastAPI dev server (uvicorn) — adjust with API_TARGET if it runs elsewhere.
const API_TARGET = process.env.API_TARGET || "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    port: 5173,
    // Only backend routes are proxied; client-side routes are served by Vite.
    proxy: {
      "/api": API_TARGET,
      "/health": API_TARGET,
    },
  },
});
