import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development (npm run dev) API calls are proxied to the Python server.
// In production the Python server serves the built files from web/dist.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": "http://127.0.0.1:8765" },
  },
});
