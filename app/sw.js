'use strict';
// Permite abrir la app sin conexión.
const CACHE_APP = 'app-v3'; // cambia el número al publicar cambios de diseño o código
const ARCHIVOS = ['./', 'estilo.css', 'app.js', 'manifest.webmanifest', 'logo.png',
  'icono-192.png', 'icono-512.png', 'noticias.json'];
const ESPERA_MS = 2000;

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE_APP).then(c => c.addAll(ARCHIVOS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(ks => Promise.all(ks.filter(k => k !== CACHE_APP).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// Página y noticias: primero internet; si falla o tarda, la copia guardada.
async function redPrimero(peticion, clave) {
  const cache = await caches.open(CACHE_APP);
  const red = fetch(peticion, { cache: 'no-cache' }).then(async r => {
    if (r.ok && !r.redirected) await cache.put(clave, r.clone());
    return r;
  });
  red.catch(() => {});
  const copia = await cache.match(clave);
  if (!copia) return red;
  const espera = new Promise(ok => setTimeout(ok, ESPERA_MS, copia));
  return Promise.race([red, espera]).catch(() => copia);
}

// Diseño y código: la copia al momento, y se renueva por detrás.
async function copiaPrimero(peticion) {
  const cache = await caches.open(CACHE_APP);
  const copia = await cache.match(peticion);
  const red = fetch(peticion, { cache: 'no-cache' }).then(async r => {
    if (r.ok && !r.redirected) await cache.put(peticion, r.clone());
    return r;
  });
  red.catch(() => {});
  return copia || red;
}

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.startsWith('/cdn-cgi/')) return; // inicio de sesión de Cloudflare
  if (e.request.mode === 'navigate') e.respondWith(redPrimero(e.request, './')); // también al compartir (?enlace=...)
  else if (url.pathname.endsWith('/noticias.json')) e.respondWith(redPrimero(e.request, e.request));
  else e.respondWith(copiaPrimero(e.request));
});
