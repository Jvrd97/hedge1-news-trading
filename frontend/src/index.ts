import { serve } from "bun";
import index from "./index.html";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

const server = serve({
  routes: {
    // Forward all /api/* calls to the FastAPI backend so relative `apiFetch`
    // calls work seamlessly in dev (browser sees same-origin).
    "/api/*": async req => {
      const incoming = new URL(req.url);
      const target = `${BACKEND_URL}${incoming.pathname}${incoming.search}`;
      const headers = new Headers(req.headers);
      headers.delete("host");
      const init: RequestInit = {
        method: req.method,
        headers,
        redirect: "manual",
      };
      if (req.method !== "GET" && req.method !== "HEAD") {
        init.body = await req.arrayBuffer();
      }
      return fetch(target, init);
    },

    // Serve index.html for everything else (SPA fallback).
    "/*": index,
  },

  development: process.env.NODE_ENV !== "production" && {
    hmr: true,
    console: true,
  },
});

console.log(`🚀 Frontend at ${server.url} → backend ${BACKEND_URL}`);
