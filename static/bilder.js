// Seitenbilder: Jede PDF-Seite wird einmal mit PDF.js gezeichnet und als Bild im Gerätespeicher abgelegt.
// Danach zeigt die Mappe nur noch fertige Bilder – Blättern wie in einer Bildergalerie, ohne Zwischenladen.
// Die eigenen Stimmen werden nach jedem Abgleich im Hintergrund vorbereitet (vorbereiten), alles andere
// beim ersten Ansehen. Was nicht mehr zur eigenen Mappe gehört, räumt offline.js beim Abgleich weg.
import { ladePdfjs } from "/static/notenansicht.js";
import { BILDER, bildSchluessel } from "/static/offline.js";

const BREITE = 1800;                         // Pixel – scharf auf Tablets, sparsam im Speicher
const speicher = "caches" in window && window.isSecureContext;
const infos = new Map();                     // pdf-url -> Promise<{seiten: [[b, h], …]}>
const dokumente = new Map();                 // pdf-url -> Promise<PDF.js-Dokument> (die letzten paar)
const fluechtig = new Map();                 // ohne Gerätespeicher: url#n -> Blob

const bildUrl = (k, n) => `/offline-bild/${k}/${n}`;
const infoUrl = k => `/offline-bild/${k}/info`;

// ---- Warteschlange: immer nur eine Seite gleichzeitig zeichnen; Anfragen der Ansicht vor Vorbereitung
const schlange = { hoch: [], niedrig: [], laeuft: false };
function einreihen(arbeit, wichtig) {
  return new Promise((ok, fehler) => {
    (wichtig ? schlange.hoch : schlange.niedrig).push({ arbeit, ok, fehler });
    abarbeiten();
  });
}
async function abarbeiten() {
  if (schlange.laeuft) return;
  schlange.laeuft = true;
  try {
    for (;;) {
      const auftrag = schlange.hoch.shift() || schlange.niedrig.shift();
      if (!auftrag) break;
      try { auftrag.ok(await auftrag.arbeit()); } catch (e) { auftrag.fehler(e); }
      // Hintergrundarbeit in kleinen Häppchen, damit Wischen flüssig bleibt
      if (!schlange.hoch.length) await new Promise(r => (window.requestIdleCallback || setTimeout)(r, { timeout: 300 }));
    }
  } finally { schlange.laeuft = false; }
}

function dokument(url) {
  if (!dokumente.has(url)) {
    dokumente.set(url, (async () => {
      const lib = await ladePdfjs();
      const r = await fetch(url, { credentials: "same-origin" });
      if (!r.ok) throw new Error("PDF nicht erreichbar");
      return lib.getDocument({ data: new Uint8Array(await r.arrayBuffer()) }).promise;
    })());
    dokumente.get(url).catch(() => dokumente.delete(url));
    while (dokumente.size > 3) {             // Speicher: nur die zuletzt benutzten offen halten
      const [alt, p] = dokumente.entries().next().value;
      dokumente.delete(alt);
      p.then(d => d.destroy()).catch(() => {});
    }
  } else {                                   // als zuletzt benutzt markieren
    const p = dokumente.get(url); dokumente.delete(url); dokumente.set(url, p);
  }
  return dokumente.get(url);
}

// Seitenzahl und -größen einer Stimme (für das Layout, bevor die Bilder da sind)
export function info(url) {
  if (!infos.has(url)) {
    infos.set(url, (async () => {
      const k = bildSchluessel(url);
      if (speicher && k) {
        const r = await caches.match(infoUrl(k));
        if (r) return r.json();
      }
      const doc = await dokument(url);
      const seiten = [];
      for (let i = 1; i <= doc.numPages; i++) {
        const vp = (await doc.getPage(i)).getViewport({ scale: 1 });
        seiten.push([Math.round(vp.width), Math.round(vp.height)]);
      }
      const ergebnis = { seiten };
      if (speicher && k) await (await caches.open(BILDER)).put(infoUrl(k), new Response(JSON.stringify(ergebnis),
        { headers: { "Content-Type": "application/json" } }));
      return ergebnis;
    })());
    infos.get(url).catch(() => infos.delete(url));
  }
  return infos.get(url);
}

// Schon bekannt, ohne zu warten? (für sofortiges Layout beim Öffnen)
export function infoSofort(url) {
  try { return JSON.parse(localStorage.getItem("notenarchiv-seiten:" + url) || "null"); } catch (e) { return null; }
}
export async function infoMerken(url) {
  const i = await info(url);
  try { localStorage.setItem("notenarchiv-seiten:" + url, JSON.stringify(i)); } catch (e) { /* voll */ }
  return i;
}

async function zeichnen(url, n) {
  const doc = await dokument(url);
  const seite = await doc.getPage(n);
  const vp = seite.getViewport({ scale: BREITE / seite.getViewport({ scale: 1 }).width });
  const c = document.createElement("canvas");
  c.width = Math.round(vp.width); c.height = Math.round(vp.height);
  const ctx = c.getContext("2d");
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, c.width, c.height);
  await seite.render({ canvasContext: ctx, viewport: vp }).promise;
  let blob = await new Promise(r => c.toBlob(r, "image/webp", .85));
  if (!blob || blob.type !== "image/webp") blob = await new Promise(r => c.toBlob(r, "image/jpeg", .88));
  c.width = c.height = 0;
  return blob;
}

// Bild einer Seite als Blob – vom Gerät, sonst jetzt zeichnen (und für das nächste Mal speichern)
async function bildBlob(url, n, wichtig) {
  const k = bildSchluessel(url);
  if (speicher && k) {
    const r = await caches.match(bildUrl(k, n));
    if (r) return r.blob();
  } else if (fluechtig.has(url + "#" + n)) return fluechtig.get(url + "#" + n);
  const blob = await einreihen(() => zeichnen(url, n), wichtig);
  if (speicher && k) await (await caches.open(BILDER)).put(bildUrl(k, n), new Response(blob, { headers: { "Content-Type": blob.type } }));
  else fluechtig.set(url + "#" + n, blob);
  return blob;
}

// Für die Ansicht: Objekt-URL des Seitenbilds (nach Gebrauch mit URL.revokeObjectURL freigeben)
export async function seite(url, n) {
  return URL.createObjectURL(await bildBlob(url, n, true));
}

// Nach dem Abgleich: eigene Stimmen im Hintergrund in Bilder umwandeln
let vorbereitung = null;
export function vorbereiten(urls) {
  if (!speicher) return;
  const vorher = vorbereitung || Promise.resolve();
  vorbereitung = vorher.then(async () => {
    for (const url of urls) {
      try {
        const k = bildSchluessel(url);
        if (!k) continue;
        const i = await infoMerken(url);
        for (let n = 1; n <= i.seiten.length; n++) {
          if (await caches.match(bildUrl(k, n))) continue;
          const blob = await einreihen(() => zeichnen(url, n), false);
          await (await caches.open(BILDER)).put(bildUrl(k, n), new Response(blob, { headers: { "Content-Type": blob.type } }));
        }
      } catch (e) { /* offline oder PDF fehlt – beim nächsten Mal */ }
    }
  });
  return vorbereitung;
}
