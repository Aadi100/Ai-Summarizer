// Caches the app's own page files so it opens fast and installs as an app. API calls always go to the server.
const CACHE = "radixyn-notes-v8";
const SHELL = ["/", "/index.html", "/css/tokens.css", "/css/app.css", "/app.js", "/i18n.js", "/icons.svg", "/icon.svg", "/manifest.json", "/fonts/plex-latin.woff2", "/fonts/newsreader-latin.woff2"];
self.addEventListener("install", (e) => e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", (e) => e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/") || url.pathname.startsWith("/billing/")) return;
  // network first, cache as fallback (so updates show at once when online)
  e.respondWith(fetch(e.request).then((r) => { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); return r; }).catch(() => caches.match(e.request)));
});
