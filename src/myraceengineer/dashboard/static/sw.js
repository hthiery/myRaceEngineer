// Hält die Seite im Browser vor, damit sie sich auch öffnen lässt, wenn die Hauptanwendung nicht läuft.
// Läuft sie, kommt immer die aktuelle Fassung vom Server. Daten (/api/) werden nie gespeichert.
const CACHE = "mre-shell";
const SHELL = ["/", "/app.js", "/i18n.js", "/style.css", "/icons.svg", "/favicon.svg", "/tray.svg",
  "/barlow-400.woff2", "/barlow-600.woff2", "/barlow-700.woff2", "/barlow-condensed-600.woff2", "/barlow-condensed-700.woff2"];

self.addEventListener("install", (e) => {
  self.skipWaiting();
  e.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)));
});
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || !SHELL.includes(url.pathname)) return;
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    try {
      const res = await fetch(e.request);
      if (res.ok) await cache.put(url.pathname, res.clone());
      return res;
    } catch (err) {
      const saved = await cache.match(url.pathname);
      if (saved) return saved;
      throw err;
    }
  })());
});
