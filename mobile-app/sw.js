/*
 * AgroWise Field — Service Worker
 *
 * Three strategies, by request kind:
 *   /api/*        network-only  — live data must always be fresh
 *   the HTML doc  network-first — so a redeploy actually reaches installed
 *                                 users, falling back to cache when offline
 *   everything    cache-first   — icons/manifest are content-addressed by the
 *   else                          CACHE version and change rarely
 *
 * The document was cache-first before, which meant an installed app kept
 * serving the shell it was first installed with forever — the only way to push
 * an update was to remember to bump CACHE on every single release. Anything
 * that ships a new index.html (every backend deploy does, since the backend
 * serves it) was silently invisible to existing installs.
 */
const CACHE = 'agrowise-mobile-v4';
const SHELL = [
  './',
  './index.html',
  './manifest.json',
  './icons/icon-192.png',
  './icons/icon-512.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

function cachePut(request, response) {
  if (response && response.ok && request.method === 'GET') {
    const copy = response.clone();
    caches.open(CACHE).then((cache) => cache.put(request, copy));
  }
  return response;
}

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  const sameOrigin = url.origin === location.origin;

  // Live data: never serve from cache
  if (url.pathname.includes('/api/')) return;

  // The app shell document: network-first, so redeploys propagate. Falls back
  // to the cached copy the moment the network fails, which is what keeps the
  // app opening instantly in a field with no signal.
  const isDocument = event.request.mode === 'navigate' ||
                     (sameOrigin && /(^|\/)(index\.html)?$/.test(url.pathname));
  if (isDocument) {
    event.respondWith(
      fetch(event.request)
        .then((response) => (sameOrigin ? cachePut(event.request, response) : response))
        .catch(() => caches.match(event.request).then((cached) => cached || caches.match('./index.html')))
    );
    return;
  }

  // Static assets: cache-first with network fallback
  event.respondWith(
    caches.match(event.request).then((cached) => {
      if (cached) return cached;
      return fetch(event.request).then((response) =>
        sameOrigin ? cachePut(event.request, response) : response
      );
    })
  );
});
