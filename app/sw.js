// FastFact: guarda la app para que abra rápido y sin conexión.
// Las noticias se piden siempre a la red; si no hay red, se usan las últimas guardadas.
const CACHE = 'fastfact-v4';
const BASE = ['./', './index.html', './manifest.webmanifest', './icon-192.png', './icon-512.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(BASE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin) return;
  const sinQuery = new Request(u.origin + u.pathname);
  e.respondWith(
    fetch(e.request).then(r => {
      if (r.ok) { const copia = r.clone(); caches.open(CACHE).then(c => c.put(sinQuery, copia)); }
      return r;
    }).catch(() => caches.match(sinQuery).then(r => r || caches.match('./index.html')))
  );
});
