/* Authored Pages adapter input; never used by the native Manus loader. */
const CACHE = "bald-brawler-binaries-v1:" + self.registration.scope;
const ACTIVE_BINARIES = ["game-fc74679e3b97.wasm", "game-4b01944daac0.pck"];
const ACTIVE_URLS = new Set(ACTIVE_BINARIES.map(name => new URL(name, self.registration.scope).href));
const VERSIONED_BINARY = /^game-[a-f0-9]{12}\.(wasm|pck)$/;

function valid(response, url) {
  if (!response || response.status !== 200 || response.type === 'opaque') return false;
  const mime = (response.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
  return url.pathname.endsWith('.wasm') ? mime === 'application/wasm' : mime === 'application/octet-stream';
}

async function prune(cache) {
  // Keep active content and one older entry per type. Unchanged WASM survives
  // a PCK-only release; no foreign cache or HTML is deleted/cached.
  const keys = await cache.keys();
  const previous = new Set();
  for (const request of keys.reverse()) {
    if (ACTIVE_URLS.has(request.url)) continue;
    const type = new URL(request.url).pathname.split('.').pop();
    if (!previous.has(type)) previous.add(type);
    else await cache.delete(request);
  }
}

self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    try { await prune(await caches.open(CACHE)); } catch (_) { /* Network remains usable. */ }
    await self.clients.claim();
  })());
});
self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || request.headers.has('range') || url.origin !== self.location.origin ||
      url.search || !VERSIONED_BINARY.test(url.pathname.split('/').pop()) || !ACTIVE_URLS.has(url.href)) return;
  event.respondWith((async () => {
    let cache;
    try {
      cache = await caches.open(CACHE);
      const cached = await cache.match(request);
      if (valid(cached, url)) return cached;
      if (cached) await cache.delete(request);
    } catch (_) { cache = null; }
    const response = await fetch(request);
    // Do not wait for a large cache write before returning the original stream.
    if (cache && valid(response, url)) {
      event.waitUntil(cache.put(request, response.clone()).then(() => prune(cache)).catch(() => {}));
    }
    return response;
  })());
});
