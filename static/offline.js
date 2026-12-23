// Offline-Noten: gleicht die eigenen Stimmen mit dem Server ab und speichert sie auf dem Gerät.
// Nur die zugewiesene Stimme je Stück wird gespeichert; alle anderen Stimmen gibt es online.
const APP = "notenarchiv-app-v1";
const NOTEN = "notenarchiv-noten";
const DATEN = "/offline/daten.json";
const PDFJS = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/";
const APP_DATEIEN = ["/offline", "/static/style.css", "/static/notenansicht.js", "/static/offline.js",
  "/manifest.webmanifest", "/static/icon-192.png", PDFJS + "pdf.min.mjs", PDFJS + "pdf.worker.min.mjs"];

export const moeglich = () => "serviceWorker" in navigator && "caches" in window && window.isSecureContext;

export async function gespeicherteDaten() {
  if (!("caches" in window)) return null;
  const r = await (await caches.open(APP)).match(DATEN);
  return r ? r.json() : null;
}

// Abgleich: neue/geänderte Stimmen laden, dann Liste speichern, dann Veraltetes löschen.
export async function abgleichen(melden = () => {}) {
  const lauf = async () => {
    const antwort = await fetch(DATEN, { cache: "no-store", credentials: "same-origin" });
    if (!antwort.ok || antwort.redirected) throw new Error("nicht angemeldet");
    const daten = await antwort.json();
    const app = await caches.open(APP);
    const vorher = await gespeicherteDaten();
    if (vorher && vorher.benutzer !== daten.benutzer) await caches.delete(NOTEN);   // anderer Benutzer
    await Promise.all(APP_DATEIEN.map(u => fetch(u, { cache: "no-cache", credentials: "same-origin" })
      .then(r => r.ok && !r.redirected ? app.put(u, r) : null).catch(() => null)));
    const noten = await caches.open(NOTEN);
    const soll = new Set();
    daten.mappen.forEach(m => m.stuecke.forEach(st => st.pdf && soll.add(new URL(st.pdf, location.href).href)));
    let neu = 0, fehler = 0, i = 0;
    for (const url of soll) {
      i++;
      if (await noten.match(url)) continue;
      melden(`lädt Noten ${i} von ${soll.size} …`);
      try {
        const r = await fetch(url, { credentials: "same-origin" });
        if (r.ok && (r.headers.get("Content-Type") || "").includes("pdf")) { await noten.put(url, r); neu++; }
        else fehler++;
      } catch (e) { fehler++; }
    }
    daten.geprueft = new Date().toISOString();
    daten.fehlen = fehler;
    await app.put(DATEN, new Response(JSON.stringify(daten), { headers: { "Content-Type": "application/json" } }));
    for (const req of await noten.keys()) if (!soll.has(req.url)) await noten.delete(req);
    return { anzahl: soll.size, neu, fehler, daten };
  };
  return navigator.locks ? navigator.locks.request("notenarchiv-abgleich", lauf) : lauf();
}

export function standText(daten) {
  if (!daten) return "noch nicht auf diesem Gerät gespeichert";
  const n = daten.mappen.reduce((s, m) => s + m.stuecke.filter(st => st.pdf).length, 0);
  const zeit = new Date(daten.geprueft).toLocaleString("de-AT", { dateStyle: "short", timeStyle: "short" });
  return `${n} Stück${n === 1 ? "" : "e"} in ${daten.mappen.length} Mappe${daten.mappen.length === 1 ? "" : "n"}`
    + ` gespeichert · zuletzt abgeglichen ${zeit}` + (daten.fehlen ? ` · ${daten.fehlen} konnten nicht geladen werden` : "");
}

// Auf jeder Seite eines Musikanten: Service Worker anmelden und bei Verbindung abgleichen.
export async function einrichten(statusEl) {
  const text = statusEl && statusEl.querySelector("[data-offline-text]");
  const zeige = t => { if (statusEl) { statusEl.hidden = false; text.textContent = t; } };
  abmeldenVorbereiten();
  if (!moeglich()) {
    zeige("sind nur über eine sichere https-Adresse möglich (z.B. die Tailscale-Adresse), nicht über http://192.168…");
    return;
  }
  await navigator.serviceWorker.register("/sw.js", { scope: "/" });
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
  zeige(standText(await gespeicherteDaten()));
  const los = async () => {
    try {
      const e = await abgleichen(zeige);
      zeige(standText(e.daten));
    } catch (err) { /* offline oder abgemeldet – beim nächsten Mal */ }
  };
  if (navigator.onLine) los();
  window.addEventListener("online", los);
}

// Beim Abmelden die gespeicherten Noten vom Gerät löschen (geteilte Tablets)
function abmeldenVorbereiten() {
  document.querySelectorAll('form[action$="/abmelden"]').forEach(f => f.addEventListener("submit", async e => {
    if (f.dataset.geleert || !("caches" in window)) return;
    e.preventDefault();
    try { await Promise.all([caches.delete(NOTEN), caches.delete(APP)]); } catch (err) { /* egal */ }
    f.dataset.geleert = "1";
    f.submit();
  }));
}
