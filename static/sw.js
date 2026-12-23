// Service Worker des Notenarchivs: hält die Stimmen eines Musikanten offline bereit.
// Was gespeichert wird, entscheidet offline.js (Abgleich mit /offline/daten.json);
// hier wird nur beantwortet, woher eine Anfrage kommt: Netz oder Gerätespeicher.
const APP = "notenarchiv-app-v1";       // Mappen-Ansicht, Stil, Skripte, PDF.js, Datenliste
const NOTEN = "notenarchiv-noten";      // die PDF-Dateien der eigenen Stimmen

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));

function mitZeitlimit(versprechen, ms) {
  return new Promise((ok, fehler) => {
    const t = setTimeout(() => fehler(new Error("Zeitüberschreitung")), ms);
    versprechen.then(r => { clearTimeout(t); ok(r); }, e => { clearTimeout(t); fehler(e); });
  });
}

async function ausSpeicher(anfrage, optionen) {
  return (await caches.match(anfrage, optionen)) || Response.error();
}

self.addEventListener("fetch", e => {
  const anfrage = e.request;
  if (anfrage.method !== "GET") return;
  const url = new URL(anfrage.url);
  const hier = url.origin === self.location.origin;

  // Stimmen-PDFs: gespeicherte Fassung (?v=…) direkt vom Gerät, sonst Netz und notfalls Gerät
  if (hier && /^\/stimme\/\d+\/pdf$/.test(url.pathname)) {
    e.respondWith((async () => {
      const gespeichert = url.searchParams.has("v") && await caches.match(anfrage);
      if (gespeichert) return gespeichert;
      try { return await fetch(anfrage); } catch (err) { return ausSpeicher(anfrage, { ignoreSearch: true }); }
    })());
    return;
  }
  // PDF.js vom CDN (feste Version): einmal geladen, dann vom Gerät
  if (url.hostname === "cdn.jsdelivr.net") {
    e.respondWith(caches.match(anfrage).then(r => r || fetch(anfrage)));
    return;
  }
  if (!hier) return;
  // Seiten: Netz; ohne Verbindung die gespeicherte Offline-Ansicht
  if (anfrage.mode === "navigate") {
    e.respondWith(mitZeitlimit(fetch(anfrage), 6000).catch(async () =>
      (await caches.match(url.pathname, { ignoreSearch: true })) || ausSpeicher("/meine-noten")));
    return;
  }
  // Die Datenliste geht immer ans Netz: Ein Abgleich darf nur gelingen, wenn der Server erreichbar ist
  // (den gespeicherten Stand liest die Seite selbst aus dem Speicher).
  if (url.pathname === "/offline/daten.json") return;
  // Stil, Skripte, Symbole: Netz zuerst, ohne Verbindung vom Gerät
  if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest") {
    e.respondWith(fetch(anfrage).catch(() => ausSpeicher(url.pathname, { ignoreSearch: true })));
  }
});
