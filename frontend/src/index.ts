import { serve } from "bun";
import { join } from "node:path";
import index from "./index.html";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

// Files in ../public/ are served at their basename ("/manifest.webmanifest",
// "/sw.js", "/icon-192.png", etc.). The service worker MUST be served from
// the site root for its scope to cover the whole SPA.
const PUBLIC_DIR = join(import.meta.dir, "..", "public");
const PUBLIC_FILES = [
  "manifest.webmanifest",
  "sw.js",
  "offline.html",
  "icon.svg",
  "icon-maskable.svg",
  "icon-192.png",
  "icon-512.png",
  "apple-touch-icon.png",
] as const;

const CONTENT_TYPE: Record<string, string> = {
  ".webmanifest": "application/manifest+json; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".html": "text/html; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
};

function publicHeaders(name: string): HeadersInit {
  const ext = name.slice(name.lastIndexOf("."));
  const type = CONTENT_TYPE[ext] ?? "application/octet-stream";
  // sw.js must never be cached — otherwise users can be stuck on an old
  // worker forever. Everything else gets a short browser cache; the SW does
  // its own runtime caching.
  const cache =
    name === "sw.js" ? "no-cache, no-store, must-revalidate" : "public, max-age=300";
  return { "Content-Type": type, "Cache-Control": cache };
}

function publicRoutes(): Record<string, (req: Request) => Response | Promise<Response>> {
  const routes: Record<string, (req: Request) => Response | Promise<Response>> = {};
  for (const name of PUBLIC_FILES) {
    routes[`/${name}`] = () => {
      const file = Bun.file(join(PUBLIC_DIR, name));
      return new Response(file, { headers: publicHeaders(name) });
    };
  }
  return routes;
}

const server = serve({
  routes: {
    ...publicRoutes(),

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
