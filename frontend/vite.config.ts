import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";

const rootDir = fileURLToPath(new URL(".", import.meta.url));

function backend() {
  try {
    const lines = readFileSync(process.env.HI_STORY_SERVER_URL_FILE || resolve(rootDir, "../data/logs/server.url"), "utf8").trim().split(/\r?\n/);
    const url = process.env.HI_STORY_BACKEND_URL || lines[0];
    if (!/^http:\/\/(127\.0\.0\.1|localhost):\d+\/?$/.test(url)) throw new Error("开发后端必须是本机地址");
    return { url, token: lines.find((line) => line.startsWith("token="))?.slice(6) || "" };
  } catch {
    return { url: "http://127.0.0.1:8765", token: "" };
  }
}

export default defineConfig({
  plugins: [react(), {
    name: "hi-story-local-development",
    apply: "serve",
    transformIndexHtml() {
      return [{ tag: "script", children: `window.__HI_STORY_TOKEN__ = ${JSON.stringify(backend().token)};`, injectTo: "head" }];
    },
  }],
  base: "./",
  build: {
    outDir: resolve(rootDir, "../web"),
    // Clean stale hashed bundles on every build so web/assets stays minimal.
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    proxy: {
      "/api": backend().url,
      "/brand-logo.png": backend().url,
    },
  },
});
