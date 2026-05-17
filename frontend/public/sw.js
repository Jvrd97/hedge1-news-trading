/**
 * Hedge1 service worker — shell-only caching.
 *
 * Trading data must NEVER come from a stale cache, so `/api/*` is always
 * network-only. The cache exists exclusively to make the app shell
 * (HTML + JS bundle + CSS + icons) installable as a real PWA on iOS/Android.
 *
 * Bump CACHE_VERSION whenever the shell shape changes to evict old assets.
 */

const CACHE_VERSION = "hedge1-shell-v1";
const SHELL_ASSETS = [
  "/",
  "/manifest.webmanifest",
  "/icon-192.png",
  "/icon-512.png",
  "/icon-maskable.svg",
  "/apple-touch-icon.png",
  "/offline.html",
];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE_VERSION).then(cache => cache.addAll(SHELL_ASSETS)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches
      .keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE_VERSION).map(k => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", event => {
  const req = event.request;

  // Only GET is cacheable; everything else passes straight through.
  if (req.method !== "GET") return;

  const url = new URL(req.url);

  // Same-origin only. Cross-origin (e.g. third-party CDN) bypass the SW.
  if (url.origin !== self.location.origin) return;

  // Trading API: always network. If offline, surface the failure to the app
  // (TanStack Query already handles loading/error states) instead of lying
  // with stale prices.
  if (url.pathname.startsWith("/api/")) {
    event.respondWith(fetch(req));
    return;
  }

  // Shell: cache-first, fall back to network, then to the offline page for
  // navigation requests so the standalone PWA never shows the raw browser
  // error screen.
  event.respondWith(
    caches.match(req).then(cached => {
      if (cached) return cached;
      return fetch(req)
        .then(response => {
          // Opportunistic runtime cache for hashed JS/CSS chunks served from
          // the same origin. Skip non-OK responses so we never trap a 404/500.
          if (response.ok && response.type === "basic") {
            const clone = response.clone();
            caches.open(CACHE_VERSION).then(cache => cache.put(req, clone));
          }
          return response;
        })
        .catch(() => {
          if (req.mode === "navigate") {
            return caches.match("/offline.html") as Promise<Response>;
          }
          return new Response("", { status: 504, statusText: "Offline" });
        });
    }),
  );
});
