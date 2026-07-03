import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
// In dev (`npm run dev`, port 5173) the JSON API is proxied to the FastAPI backend
// (`python cli.py ui`, port 8787). In prod, `npm run build` emits ./dist which FastAPI
// serves directly (see ui/server.py), so there is no proxy — same-origin /api works.
export default defineConfig({
    plugins: [react()],
    server: {
        port: 5173,
        proxy: {
            "/api": "http://127.0.0.1:8787",
        },
    },
    build: {
        outDir: "dist",
        emptyOutDir: true,
    },
});
