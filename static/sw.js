const VERSION = "v7.4-csrf-fresh";
const SHELL_CACHE = `app-shell-${VERSION}`;
const RUNTIME_CACHE = `runtime-${VERSION}`;
const API_CACHE = `api-${VERSION}`;

const CORE_PAGES = ["/", "/excel-analysis", "/log-analyzer", "/notes", "/plan-generator", "/meeting-minutes", "/settings"];
const PRECACHE_URLS = [
  "/static/css/theme.css",
  "/static/css/polish.css",
  "/static/css/design-system.css",
  "/static/js/components.js",
  "/static/js/v5-sync.js",
  "/static/manifest.json",
  "/static/offline.html",
];

// 页面 HTML 里带着当前会话的 CSRF token，不能先给缓存再后台更新：
// 那样用户会拿到上一会话的 token，POST 一律 403，前端还会不停刷新重试。
// 所以文档请求一律「网络优先」，只有断网时才回落到缓存。
async function networkFirstPage(request) {
  const cache = await caches.open(RUNTIME_CACHE);
  try {
    const fresh = await fetch(request);
    if (fresh && fresh.ok) {
      cache.put(request, fresh.clone()).catch(() => {});
    }
    return fresh;
  } catch (err) {
    const cached = (await cache.match(request)) || (await caches.match(request));
    if (cached) return cached;
    const offline = await caches.match("/static/offline.html");
    return offline || new Response("离线状态，请检查网络连接", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
}

async function networkFirstWithCache(request, cacheName) {
  const cache = await caches.open(cacheName);
  try {
    const fresh = await fetch(request);
    if (fresh && fresh.ok) cache.put(request, fresh.clone()).catch(() => {});
    return fresh;
  } catch (err) {
    const cached = await cache.match(request);
    return cached || new Response(JSON.stringify({ status: "error", error: "网络不可用", offline: true }), {
      status: 503,
      headers: { "Content-Type": "application/json" },
    });
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(RUNTIME_CACHE);
  const cached = await cache.match(request);
  if (cached) return cached;
  try {
    const fresh = await fetch(request);
    if (fresh && fresh.ok) cache.put(request, fresh.clone()).catch(() => {});
    return fresh;
  } catch (err) {
    return cached || new Response("", { status: 404 });
  }
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(RUNTIME_CACHE);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((fresh) => {
      if (fresh && fresh.ok) cache.put(request, fresh.clone()).catch(() => {});
      return fresh;
    })
    .catch(() => cached);
  return cached || network;
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE)
      .then((cache) => cache.addAll(PRECACHE_URLS).catch(() => {}))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => k !== SHELL_CACHE && k !== RUNTIME_CACHE && k !== API_CACHE)
            .map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  const accept = request.headers.get("accept") || "";
  const dest = request.destination;

  if (url.pathname.startsWith("/api/")) {
    event.respondWith(networkFirstWithCache(request, API_CACHE));
    return;
  }
  if (dest === "document" || accept.includes("text/html")) {
    event.respondWith(networkFirstPage(request));
    return;
  }
  if (dest === "image" || accept.includes("image/") || dest === "style" || dest === "script"
      || accept.includes("text/css") || accept.includes("javascript")
      || url.pathname.match(/\.(css|js|woff2?|ttf|eot)$/)) {
    event.respondWith(cacheFirst(request));
    return;
  }
  event.respondWith(staleWhileRevalidate(request));
});
