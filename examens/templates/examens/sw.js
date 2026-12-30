{% load static %}// Affiche une page claire quand il n'y a pas de connexion.
// AUCUNE donnée de patient n'est gardée ici : seulement la page « Pas de connexion »,
// son style et son logo.
const CACHE = 'hors-ligne-1';
const PAGE = '{% url "hors_ligne" %}';
const FICHIERS = ['{% static "examens/style.css" %}', '{% static "examens/logo.svg" %}', '{% static "examens/archivo.woff2" %}'];

self.addEventListener('install', function (e) {
  // « omit » : la page est demandée sans compte, donc sans rien de personnel.
  const demandes = [PAGE, ...FICHIERS].map(a => new Request(a, { credentials: 'omit', cache: 'reload' }));
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(demandes)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', function (e) {
  e.waitUntil(caches.keys()
    .then(noms => Promise.all(noms.filter(n => n !== CACHE).map(n => caches.delete(n))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', function (e) {
  if (e.request.method !== 'GET') return;
  if (e.request.mode === 'navigate') {
    e.respondWith(fetch(e.request).catch(() => caches.match(PAGE)));
  } else if (FICHIERS.includes(new URL(e.request.url).pathname)) {
    e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
  }
});
