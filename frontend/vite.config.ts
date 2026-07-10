import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// FastAPI dev server (uvicorn) — adjust if you run it elsewhere.
const API_TARGET = process.env.API_TARGET || "http://127.0.0.1:8000";

// Only backend API paths are proxied. Client-side routes (/login, /tickets,
// /broadcast) are served by Vite. /admin/token + /admin/api/* hit FastAPI.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/admin/token": API_TARGET,
      "/admin/logout": API_TARGET,
      "/admin/me": API_TARGET,
      "/admin/api": API_TARGET,
    },
  },
});
