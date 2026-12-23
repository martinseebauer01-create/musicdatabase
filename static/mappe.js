// Meine Noten: Mappe auswählen und darin blättern wie in einer echten Notenmappe.
// Grundlage ist immer der Stand auf dem Gerät (offline.js); ist der Server erreichbar, wird im
// Hintergrund abgeglichen – online und offline sieht die Ansicht gleich aus.
import { wachHalten, strichZeichnen } from "/static/notenansicht.js";
import { Streifen } from "/static/streifen.js";
import { vorbereiten } from "/static/bilder.js";
import { gespeicherteDaten, abgleichen, standText, moeglich, abmeldenVorbereiten, datenAendern, csrf,
  ausstehendeNotizen, notizSpeichern, notizenHochladen } from "/static/offline.js";

const $ = (s, wo = document) => wo.querySelector(s);
const $$ = (s, wo = document) => [...wo.querySelectorAll(s)];
const el = $("#noten");
const liste = $("[data-liste-ansicht]");

let daten = null;          // Stand vom Gerät oder Server
let erreichbar = null;     // letzter Abgleich: true/false, null = unbekannt
let mappe = null, pos = 0; // geöffnete Mappe und Stück darin
let fuer = "";             // Vertretung: id des Kollegen, für den man spielt
const ansehen = {};        // in der Vertretung nur angesehene andere Stimme je Stück (wird nicht gespeichert)
let gezeigt = [];           // je Stück: gezeigte Stimme {k, eigene, hinweis}
let gezeigtIds = "";       // Stückliste, für die der Streifen gebaut ist

const anzeige = document.createElement("div");
anzeige.className = "blatt-anzeige";
el.append(anzeige);
const streifen = new Streifen(el, {
  position: (i, seite, seiten) => {
    anzeige.textContent = seiten > 1 ? `${seite} / ${seiten}` : "";
    if (i !== pos) { pos = i; kopfZeigen(true); }
  },
  seiteBereit: (rahmen, i, nr) => ebeneAnlegen(rahmen, i, nr),
  seiteWeg: (i, nr) => ebenen.delete(`${i}:${nr}`),
  rand: richtung => randHinweis(richtung < 0),
  mitte: () => el.classList.toggle("zeige-leiste"),
});
let einpassen = localStorage.getItem("notenarchiv-ganze-seite") === "1";

// ------------------------------------------------------------------ Netz & Abgleich

function netzZeigen() {
  const off = !navigator.onLine || erreichbar === false;
  $$("[data-netz]").forEach(n => { n.hidden = !off; });
  $("[data-wahl]").disabled = off && !fuer;
}

async function holen() {
  if (!navigator.onLine) { erreichbar = false; netzZeigen(); return; }
  try {
    let neu;
    if (moeglich()) {
      neu = (await abgleichen(t => { $("[data-stand]").textContent = "Abgleich: " + t; })).daten;
    } else {                                   // ohne https: nur online, nichts auf dem Gerät
      await notizenHochladen();
      const r = await fetch("/offline/daten.json", { cache: "no-store", credentials: "same-origin" });
      if (!r.ok || r.redirected) throw new Error("nicht angemeldet");
      neu = await r.json();
    }
    erreichbar = true;
    uebernehmen(neu);
    if (moeglich()) vorbereiten([...new Set(neu.mappen.flatMap(m => m.stuecke.map(st => st.pdf)).filter(Boolean))]);
  } catch (e) {
    erreichbar = false;
  }
  netzZeigen();
  standZeigen();
}

function standZeigen() {
  $("[data-stand]").textContent = !moeglich()
    ? "Hinweis: Offline-Noten gibt es nur über die sichere https-Adresse (z.B. die Tailscale-Adresse)."
    : daten && daten.geprueft ? "📥 " + standText(daten) + " – deine Stimmen funktionieren auch ohne Internet."
    : "";
}

function uebernehmen(neu) {
  daten = neu;
  // Notizen vom Admin ausgeschaltet: Stift-Knopf verstecken (ältere Daten ohne Angabe = an)
  const notizenAn = !(daten.funktionen && daten.funktionen.notizen === false);
  $("[data-stift]").hidden = !notizenAn;
  if (!notizenAn && el.classList.contains("zeichnen")) stiftAus();
  if (!el.hidden && mappe) {
    mappe = daten.mappen.find(m => m.id === mappe.id) || null;
    if (!mappe) { schliessen(); return; }
    pos = Math.min(pos, mappe.stuecke.length - 1);
    vertretungFuellen();
    aufbauen();
    ebenen.forEach(e => {
      if (!speicherTimer[`${e.sid}:${e.nr}`]) e.striche = eigeneNotizen(e.sid, e.nr).slice();
      zeichneEbene(e);
    });
  }
  mappenZeigen();
}

// ------------------------------------------------------------------ Mappen-Auswahl

function text(tag, inhalt, klasse) {
  const e = document.createElement(tag);
  if (inhalt != null) e.textContent = inhalt;
  if (klasse) e.className = klasse;
  return e;
}

function mappenZeigen() {
  const ziel = $("[data-mappen]");
  ziel.replaceChildren();
  if (!daten) {
    ziel.append(text("div", navigator.onLine ? "Mappen werden geladen …"
      : "Auf diesem Gerät ist noch nichts gespeichert. Öffne die Seite einmal mit Internet.", "karte leer"));
    return;
  }
  if (!daten.mappen.length) ziel.append(text("div", "Für dich ist noch keine Mappe freigegeben.", "karte leer"));
  const gitter = text("div", null, "mappen-gitter");
  for (const m of daten.mappen) {
    const karte = text("section", null, "karte mappe-karte");
    const auf = text("button", null, "mappe-oeffnen");
    auf.type = "button";
    auf.append(text("span", "📁", "mappe-symbol"), text("b", m.name));
    const n = m.stuecke.length;
    auf.append(text("small", [m.beschreibung, `${n} Stück${n === 1 ? "" : "e"}`].filter(Boolean).join(" · ")));
    const stimme = m.eigene || m.zugewiesen;
    if (stimme) auf.append(text("span", "deine Stimme: " + stimme + (m.eigene ? " (getauscht)" : ""), "etikett"));
    auf.addEventListener("click", () => oeffnen(m.id));
    karte.append(auf);

    const mehr = document.createElement("details");
    mehr.append(text("summary", "Einstellungen"));
    if (m.optionen.length) {
      const lab = text("label", "Standard-Stimme in dieser Mappe ", "inline-label");
      const sel = document.createElement("select");
      sel.append(new Option(m.zugewiesen ? "wie vorgesehen: " + m.zugewiesen : "wie vorgesehen", ""));
      m.optionen.forEach(o => sel.append(new Option(o, o, false, o === m.eigene)));
      sel.addEventListener("change", async () => {
        if (!(await senden(`/meine-noten/mappe/${m.id}/stimme`, { stimme: sel.value }))) {
          alert("Das geht nur mit Internet."); sel.value = m.eigene; return;
        }
        holen();
      });
      lab.append(sel);
      mehr.append(lab, text("p", "Gilt für alle Stücke der Mappe. Für einzelne Stücke wählst du die Stimme direkt beim Blättern.", "hinweis"));
    }
    const zip = text("a", "Alle Stimmen als ZIP herunterladen", "link");
    zip.href = `/mappe/${m.id}/zip`;
    mehr.append(zip);
    karte.append(mehr);
    gitter.append(karte);
  }
  ziel.append(gitter);
}

async function senden(url, felder) {
  const fd = new FormData();
  fd.append("csrf", csrf());
  fd.append("zurueck", "json");
  Object.entries(felder).forEach(([k, v]) => fd.append(k, v));
  try {
    const r = await fetch(url, { method: "POST", body: fd, credentials: "same-origin" });
    return r.ok && !r.redirected;
  } catch (e) { return false; }
}

// ------------------------------------------------------------------ Mappe ansehen

function merkSchluessel() { return `notenarchiv-pos-${daten.benutzer}-${mappe.id}`; }

function oeffnen(mid, fuerId = "", stueckId = null, verlauf = true) {
  mappe = daten && daten.mappen.find(m => m.id === mid);
  if (!mappe) return;
  fuer = mappe.kollegen.some(k => String(k.id) === String(fuerId)) ? String(fuerId) : "";
  let start = 0;
  const gemerkt = stueckId ?? +(localStorage.getItem(merkSchluessel()) || 0);
  const i = mappe.stuecke.findIndex(st => st.id === gemerkt);
  if (i >= 0) start = i;
  liste.hidden = true;
  el.hidden = false;
  el.classList.add("vollbild", "zeige-leiste");
  document.body.classList.add("hat-vollbild");
  vertretungFuellen();
  einpassenSetzen(einpassen);
  pos = start;
  gezeigtIds = "";
  aufbauen();
  if (verlauf) history.pushState({ mappe: mid }, "", adresse());
  streifen.zuStueck(start);
  kopfZeigen();
  if (!wachGehalten) { wachGehalten = true; wachHalten(); }
}
let wachGehalten = false;

function schliessen(verlauf = true) {
  stiftAus();
  el.hidden = true;
  el.classList.remove("vollbild", "zeige-leiste");
  document.body.classList.remove("hat-vollbild");
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  $("[data-inhalt-panel]").hidden = true;
  liste.hidden = false;
  mappe = null;
  gezeigtIds = "";
  streifen.setze([]);
  ebenen.clear();
  if (verlauf && location.hash) history.pushState(null, "", location.pathname);
  mappenZeigen();
}

function adresse() {
  if (!mappe) return location.pathname;
  const st = mappe.stuecke[pos];
  return `${location.pathname}#mappe-${mappe.id}` + (st ? `/stueck-${st.id}` : "") + (fuer ? `/fuer-${fuer}` : "");
}

function vertretungFuellen() {
  const sel = $("[data-vertretung]");
  sel.replaceChildren(new Option("– ich selbst –", ""));
  mappe.kollegen.forEach(k => sel.append(new Option(
    `für ${k.name}` + (k.stimme ? ` (${k.stimme})` : ""), String(k.id), false, String(k.id) === fuer)));
  $("[data-vertretung-feld]").hidden = !mappe.kollegen.length;
  el.classList.toggle("vertretung", !!fuer);
}

// Welche Stimme wird in diesem Stück gezeigt? {k: Kandidat, eigene: bool, hinweis}
function anzeigeStimme(st) {
  if (fuer) {
    const id = ansehen[st.id] ?? st.vertretung[fuer];
    const k = st.kandidaten.find(k => k.id === id);
    const name = mappe.kollegen.find(k => String(k.id) === fuer)?.name || "";
    if (k) return { k, eigene: false, hinweis: `Du spielst für ${name}` };
    const e = st.kandidaten.find(k => k.id === st.stimme_id);
    return { k: e, eigene: true, hinweis: `${name} hat hier keine Stimme für dich – deine eigene` };
  }
  const k = st.kandidaten.find(k => k.id === st.stimme_id);
  return { k, eigene: true, hinweis: st.selbst_gewaehlt ? "für dieses Stück selbst gewählt" : "" };
}

// Streifen für die geöffnete Mappe bauen bzw. nur geänderte Stimmen austauschen (Position bleibt)
function aufbauen() {
  if (!mappe) return;
  pos = Math.max(0, Math.min(pos, mappe.stuecke.length - 1));
  gezeigt = mappe.stuecke.map(anzeigeStimme);
  const teile = gezeigt.map(g => ({ url: g.k ? g.k.pdf : null,
    leer: "In diesem Stück gibt es keine Stimme für deine Instrumente." }));
  const ids = mappe.stuecke.map(st => st.id).join(",");
  if (ids !== gezeigtIds) {
    const bisher = mappe.stuecke[pos] && mappe.stuecke[pos].id;
    gezeigtIds = ids;
    streifen.setze(teile);
    streifen.zuStueck(Math.max(0, mappe.stuecke.findIndex(st => st.id === bisher)));
  } else {
    teile.forEach((t, i) => streifen.ersetze(i, t.url, t.leer));
  }
  kopfZeigen();
}

// Leiste oben: Titel, Nummer, Stimmenauswahl des gerade sichtbaren Stücks
function kopfZeigen(gewechselt = false) {
  if (!mappe || !mappe.stuecke.length) return;
  const i = pos, st = mappe.stuecke[i];
  try { localStorage.setItem(merkSchluessel(), st.id); } catch (e) { /* egal */ }
  history.replaceState(history.state, "", adresse());
  $("[data-titel]").textContent = st.titel;
  $("[data-nr]").textContent = `${i + 1} / ${mappe.stuecke.length}` + (st.komponist ? " · " + st.komponist : "");
  $$("[data-stueck]").forEach(b => { b.disabled = (+b.dataset.stueck < 0 ? i === 0 : i === mappe.stuecke.length - 1); });
  document.title = st.titel + " · " + mappe.name;

  const { k, hinweis } = gezeigt[i] || anzeigeStimme(st);
  const wahl = $("[data-wahl]");
  wahl.replaceChildren(...st.kandidaten.map(c => new Option(
    c.stimme + (c.wer.length ? ` (${c.wer.join(", ")})` : ""), c.id, false, k && c.id === k.id)));
  if (!st.kandidaten.length) wahl.append(new Option("keine Stimme für dich", ""));
  $("[data-wahl-info]").textContent = hinweis;
  wahl.title = hinweis;
  const xml = $("[data-musicxml]");
  if (xml) {
    xml.hidden = !(k && k.musicxml);
    if (k && k.musicxml) xml.href = k.musicxml;
  }
  netzZeigen();
  if (gewechselt && !el.classList.contains("zeige-leiste")) {
    const h = text("div", st.titel, "rand-hinweis stueck-blitz");   // kurz zeigen, welches Stück jetzt kommt
    el.append(h);
    setTimeout(() => h.remove(), 1400);
  }
}

// Zu einem Stück springen (Inhalt, Knöpfe)
function stueck(i) {
  if (!mappe) return;
  if (i < 0 || i >= mappe.stuecke.length) { randHinweis(i < 0); return; }
  pos = i;
  streifen.zuStueck(i);
  kopfZeigen();
}

function einpassenSetzen(an) {
  einpassen = an;
  el.classList.toggle("einpassen", an);
  $("[data-einpassen]").setAttribute("aria-pressed", String(an));
  try { localStorage.setItem("notenarchiv-ganze-seite", an ? "1" : "0"); } catch (e) { /* egal */ }
}

function randHinweis(anfang) {
  const h = text("div", anfang ? "Anfang der Mappe" : "Ende der Mappe – das war das letzte Stück", "rand-hinweis");
  el.append(h);
  setTimeout(() => h.remove(), 1600);
}

// ------------------------------------------------------------------ Inhalt & Suche

function inhaltZeigen() {
  const panel = $("[data-inhalt-panel]");
  panel.hidden = !panel.hidden;
  if (panel.hidden) return;
  $("[data-suche]").value = "";
  inhaltFiltern();
  $("[data-suche]").focus();
}

function suchtext(t) {
  return (t || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/ß/g, "ss");
}

// Trefferliste: Titel, Komponist, Arrangeur – oder die Nummer in der Mappe
function treffer(eingabe, ol, gewaehlt) {
  const q = suchtext(eingabe.trim());
  ol.replaceChildren();
  mappe.stuecke.forEach((st, i) => {
    if (q && !suchtext([st.titel, st.komponist, st.arrangeur].join(" ")).includes(q) && q !== String(i + 1)) return;
    const li = document.createElement("li");
    li.value = i + 1;
    const b = text("button", null, i === pos ? "aktiv" : "");
    b.type = "button";
    b.append(text("b", st.titel), " ", text("small", [st.komponist, st.stimme].filter(Boolean).join(" · ")));
    b.addEventListener("click", e => { e.stopPropagation(); gewaehlt(); stueck(i); });
    li.append(b);
    ol.append(li);
  });
  if (!ol.children.length) ol.append(text("li", "Kein Stück gefunden.", "hinweis"));
}

function inhaltFiltern() {
  treffer($("[data-suche]").value, $("[data-inhalt-liste]"), () => { $("[data-inhalt-panel]").hidden = true; });
}

// Suchfeld in der Leiste (neben Stimme und Vertretung): Treffer klappen direkt darunter auf
const schnell = $("[data-schnellsuche]"), schnellListe = $("[data-schnell-treffer]");
function schnellZu() {
  schnellListe.hidden = true;
  schnell.value = "";
  schnell.blur();                                // danach blättern Pfeiltasten/Pedal wieder
}
function schnellFiltern() {
  if (!mappe || !schnell.value.trim()) { schnellListe.hidden = true; return; }
  treffer(schnell.value, schnellListe, schnellZu);
  schnellListe.hidden = false;
}
schnell.addEventListener("input", schnellFiltern);
schnell.addEventListener("focus", schnellFiltern);
schnell.addEventListener("click", e => e.stopPropagation());
schnell.addEventListener("keydown", e => {
  const knoepfe = $$("button", schnellListe);
  if (e.key === "Enter") { e.preventDefault(); if (knoepfe[0]) knoepfe[0].click(); }
  else if (e.key === "ArrowDown" && knoepfe[0]) { e.preventDefault(); knoepfe[0].focus(); }
  else if (e.key === "Escape") { e.stopPropagation(); schnellZu(); }
});
schnellListe.addEventListener("keydown", e => {
  const knoepfe = $$("button", schnellListe), i = knoepfe.indexOf(document.activeElement);
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault(); e.stopPropagation();
    const n = i + (e.key === "ArrowDown" ? 1 : -1);
    if (n < 0) schnell.focus(); else if (knoepfe[n]) knoepfe[n].focus();
  } else if (e.key === "Escape") { e.stopPropagation(); schnellZu(); }
});
document.addEventListener("pointerdown", e => {
  if (!schnellListe.hidden && !e.target.closest(".schnellsuche")) schnellListe.hidden = true;
});

$("[data-suche]").addEventListener("input", inhaltFiltern);
$("[data-suche]").addEventListener("keydown", e => {
  if (e.key === "Enter") { const b = $("[data-inhalt-liste] button"); if (b) b.click(); }
  if (e.key === "Escape") { e.stopPropagation(); $("[data-inhalt-panel]").hidden = true; }
});

// ------------------------------------------------------------------ Handschriftliche Notizen

const ebenen = new Map();      // "Stück:Seite" -> {ink, nr, sid, striche}
const verlauf = [];            // für „Zurück“: [{ebene, vorher: Striche vor dem Schritt}]
let speicherTimer = {};

// Werkzeuge: Farben und Stärken (Stärke = Strichbreite in Tausendstel der Seitenbreite,
// beim Radierer der Radius in Zehntausendstel)
const WERKZEUGE = {
  stift: { farben: [["#222", "Schwarz"], ["#c62828", "Rot"], ["#1565c0", "Blau"], ["#2e7d32", "Grün"]],
           staerken: [[1.2, "dünn"], [2.2, "mittel"], [4, "dick"]] },
  marker: { farben: [["rgba(255,213,0,.45)", "Gelb"], ["rgba(0,200,83,.38)", "Grün"], ["rgba(255,64,129,.35)", "Pink"],
                     ["rgba(41,182,246,.4)", "Blau"], ["rgba(255,145,0,.4)", "Orange"]],
            staerken: [[7, "schmal"], [12, "mittel"], [20, "breit"]] },
  radierer: { staerken: [[70, "klein"], [170, "mittel"], [380, "groß"]] },
  strichradierer: { staerken: [[70, "klein"], [170, "mittel"], [380, "groß"]] },
};
let wahl = { art: "stift", stift: { farbe: 0, staerke: 1 }, marker: { farbe: 0, staerke: 1 },
             radierer: { staerke: 1 }, strichradierer: { staerke: 1 } };
try { Object.assign(wahl, JSON.parse(localStorage.getItem("notenarchiv-werkzeug") || "{}")); } catch (e) { /* egal */ }

function werkzeug() {
  const w = WERKZEUGE[wahl.art], einst = wahl[wahl.art];
  const staerke = (w.staerken[einst.staerke] || w.staerken[1])[0];
  return { art: wahl.art, staerke, farbe: w.farben ? (w.farben[einst.farbe] || w.farben[0])[0] : null };
}

function werkzeugeZeigen() {
  try { localStorage.setItem("notenarchiv-werkzeug", JSON.stringify(wahl)); } catch (e) { /* egal */ }
  const w = WERKZEUGE[wahl.art], einst = wahl[wahl.art];
  $$("[data-art]").forEach(b => b.classList.toggle("aktiv", b.dataset.art === wahl.art));
  const farben = $("[data-farben]");
  farben.replaceChildren();
  farben.hidden = !w.farben;
  (w.farben || []).forEach(([f, name], i) => {
    const b = text("button", null, "farbe" + (i === einst.farbe ? " aktiv" : ""));
    b.type = "button";
    b.title = name;
    b.setAttribute("aria-label", name);
    b.style.setProperty("--f", f);
    b.addEventListener("click", e => { e.stopPropagation(); einst.farbe = i; werkzeugeZeigen(); });
    farben.append(b);
  });
  const staerken = $("[data-staerken]");
  staerken.replaceChildren();
  w.staerken.forEach(([, name], i) => {
    const b = text("button", null, "staerke" + (i === einst.staerke ? " aktiv" : ""));
    b.type = "button";
    b.title = name;
    b.setAttribute("aria-label", name);
    b.style.setProperty("--d", [6, 11, 18][i] + "px");
    b.style.setProperty("--f", w.farben ? (w.farben[einst.farbe] || w.farben[0])[0] : "#999");
    b.addEventListener("click", e => { e.stopPropagation(); einst.staerke = i; werkzeugeZeigen(); });
    staerken.append(b);
  });
}
$$("[data-art]").forEach(b => b.addEventListener("click", e => {
  e.stopPropagation();
  wahl.art = b.dataset.art;
  werkzeugeZeigen();
}));
werkzeugeZeigen();

function eigeneNotizen(sid, nr) {
  const aus = ausstehendeNotizen()[`${sid}:${nr}`];
  if (aus) return aus.striche;
  return daten?.notizen?.[sid]?.[nr]?.striche || [];
}

function fremdeNotizen(sid, nr) {
  return (fuer && daten?.fremde_notizen?.[fuer]?.[sid]?.[nr]?.striche) || [];
}

function ebeneAnlegen(rahmen, i, nr) {
  const g = gezeigt[i], img = rahmen.querySelector("img");
  if (!g || !g.k || !img) return;
  const ink = document.createElement("canvas");
  ink.className = "notiz-ebene";
  ink.width = Math.round(img.naturalWidth / 2) || 900;
  ink.height = Math.round(img.naturalHeight / 2) || 1273;
  rahmen.append(ink);
  const ebene = { ink, nr, sid: g.k.id, striche: eigeneNotizen(g.k.id, nr).slice() };
  ebenen.set(`${i}:${nr}`, ebene);
  zeichneEbene(ebene);
  stiftAnmelden(ebene);
}

function zeichneEbene(ebene, kreis = null) {
  const { ink } = ebene, ctx = ink.getContext("2d");
  ctx.clearRect(0, 0, ink.width, ink.height);
  ctx.globalAlpha = .55;                      // Notizen des Kollegen: etwas blasser, nur zum Ansehen
  fremdeNotizen(ebene.sid, ebene.nr).forEach(s => strichZeichnen(ctx, s, ink.width, ink.height));
  ctx.globalAlpha = 1;
  ebene.striche.forEach(s => strichZeichnen(ctx, s, ink.width, ink.height));
  if (kreis) {                                // Radierer: zeigen, wie groß er ist
    ctx.beginPath();
    ctx.arc(kreis[0] / 10000 * ink.width, kreis[1] / 10000 * ink.height, kreis[2] / 10000 * ink.width, 0, 2 * Math.PI);
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = "rgba(0,0,0,.5)";
    ctx.setLineDash([4, 3]);
    ctx.stroke();
    ctx.setLineDash([]);
  }
}

function punkt(e, ink) {
  const r = ink.getBoundingClientRect();
  return [Math.round(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * 10000),
          Math.round(Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) * 10000)];
}

// ---- Radieren. Koordinaten 0…10000; y wird mit ver = Höhe/Breite auf das Maß der Breite gebracht.
// Punkte so dicht legen, dass der Radierer auch schnelle (lange) Strichstücke sicher trifft
function verdichten(p, schritt, ver) {
  const neu = [p[0], p[1]];
  for (let i = 2; i < p.length; i += 2) {
    const dx = p[i] - p[i - 2], dy = (p[i + 1] - p[i - 1]) * ver;
    const n = Math.ceil(Math.hypot(dx, dy) / schritt);
    for (let k = 1; k < n; k++) neu.push(Math.round(p[i - 2] + (p[i] - p[i - 2]) * k / n), Math.round(p[i - 1] + (p[i + 1] - p[i - 1]) * k / n));
    neu.push(p[i], p[i + 1]);
  }
  return neu;
}

function nahe(s, x, y, rad, ver) {            // grober Vortest über den Rahmen des Strichs
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (let i = 0; i < s.p.length; i += 2) {
    minX = Math.min(minX, s.p[i]); maxX = Math.max(maxX, s.p[i]);
    minY = Math.min(minY, s.p[i + 1]); maxY = Math.max(maxY, s.p[i + 1]);
  }
  const r = rad + s.b * 5;
  return x > minX - r && x < maxX + r && (y - minY) * ver > -r && (maxY - y) * ver > -r;
}

// teil = true: nur die berührten Stellen wegnehmen, der Rest des Strichs bleibt (in Stücken) erhalten
function radieren(striche, x, y, rad, ver, teil) {
  let geaendert = false;
  const neu = [];
  for (const s of striche) {
    if (!nahe(s, x, y, rad, ver)) { neu.push(s); continue; }
    const r = rad + s.b * 5;                  // auch den Rand eines dicken Strichs erwischen
    const p = verdichten(s.p, Math.max(10, r / 3), ver);
    const weg = i => Math.hypot(p[i] - x, (p[i + 1] - y) * ver) < r;
    let getroffen = false;
    for (let i = 0; i < p.length; i += 2) if (weg(i)) { getroffen = true; break; }
    if (!getroffen) { neu.push(s); continue; }
    geaendert = true;
    if (!teil) continue;
    let lauf = [];
    for (let i = 0; i < p.length; i += 2) {
      if (weg(i)) { if (lauf.length >= 4) neu.push({ ...s, p: lauf }); lauf = []; }
      else lauf.push(p[i], p[i + 1]);
    }
    if (lauf.length >= 4) neu.push({ ...s, p: lauf });
  }
  return geaendert ? neu : null;
}

// ---- Zoomen und Verschieben mit zwei Fingern (im Zeichenmodus). Mit Stift: ein Finger verschiebt.
let stiftGesehen = false;

function zoomVon(rahmen) { return rahmen._zoom || { s: 1, tx: 0, ty: 0 }; }
function zoomSetzen(rahmen, z) {
  rahmen._zoom = z;
  rahmen.style.transform = z.s > 1.001 ? `translate(${z.tx}px, ${z.ty}px) scale(${z.s})` : "";
  if (z.s <= 1.001) rahmen._zoom = null;
  $("[data-zoom-zurueck]").hidden = !$$(".seiten-rahmen").some(r => r._zoom);
}
function zoomZurueck() { $$(".seiten-rahmen").forEach(r => { if (r._zoom) zoomSetzen(r, { s: 1, tx: 0, ty: 0 }); }); }

function stiftAnmelden(ebene) {
  const { ink } = ebene, rahmen = ink.parentElement;
  const zeiger = new Map();                   // aktive Finger/Stifte: id -> {x, y, typ}
  let strich = null;                          // laufender Strich oder "radierer"
  let schritt = null;                         // {vorher}: Stand vor dem Schritt (für „Zurück“)
  let geste = null;

  const finger = () => [...zeiger.values()].filter(z => z.typ === "touch");
  const mitte = f => [f.reduce((a, z) => a + z.x, 0) / f.length, f.reduce((a, z) => a + z.y, 0) / f.length];
  const abstand = f => f.length > 1 ? Math.hypot(f[0].x - f[1].x, f[0].y - f[1].y) : 0;

  function gesteStart() {
    const f = finger(), z = zoomVon(rahmen), r = rahmen.getBoundingClientRect();
    geste = { z0: z, m0: mitte(f), d0: abstand(f), n: f.length, L: r.left - z.tx, T: r.top - z.ty,
              W: rahmen.offsetWidth, H: rahmen.offsetHeight, letzte: mitte(f) };
  }
  function gesteBewegen() {
    const f = finger();
    if (!f.length) return;
    if (f.length !== geste.n) { gesteStart(); return; }
    const m = mitte(f), d = abstand(f), g = geste;
    const s = Math.min(6, Math.max(1, g.d0 && d ? g.z0.s * d / g.d0 : g.z0.s));
    if (s <= 1.001) {                         // nicht gezoomt: zwei Finger scrollen eine hohe Seite
      const blatt = rahmen.closest(".noten-blatt");
      if (blatt) blatt.scrollTop -= m[1] - g.letzte[1];
      g.letzte = m;
      zoomSetzen(rahmen, { s: 1, tx: 0, ty: 0 });
      return;
    }
    g.letzte = m;
    // Der Punkt unter der Fingermitte bleibt unter den Fingern
    const px = (g.m0[0] - g.L - g.z0.tx) / g.z0.s, py = (g.m0[1] - g.T - g.z0.ty) / g.z0.s;
    let tx = m[0] - g.L - s * px, ty = m[1] - g.T - s * py;
    tx = Math.min(0, Math.max(g.W * (1 - s), tx));
    ty = Math.min(0, Math.max(g.H * (1 - s), ty));
    zoomSetzen(rahmen, { s, tx, ty });
  }

  function aufgeben() {                       // ein Strich war begonnen, dann kam der zweite Finger
    if (schritt) ebene.striche = schritt.vorher;
    strich = null; schritt = null;
    zeichneEbene(ebene);
  }

  function radierSchritt(e) {
    const w = werkzeug(), [x, y] = punkt(e, ink), ver = ink.height / ink.width;
    const neu = radieren(ebene.striche, x, y, w.staerke, ver, w.art === "radierer");
    if (neu) ebene.striche = neu;
    zeichneEbene(ebene, [x, y, w.staerke]);
  }

  ink.addEventListener("pointerdown", e => {
    if (!el.classList.contains("zeichnen")) return;
    e.preventDefault();
    try { ink.setPointerCapture(e.pointerId); } catch (x) { /* manche Geräte: egal */ }
    if (e.pointerType === "pen") stiftGesehen = true;
    zeiger.set(e.pointerId, { x: e.clientX, y: e.clientY, typ: e.pointerType });
    if (e.pointerType === "touch" && (finger().length >= 2 || stiftGesehen || geste)) {
      if (strich) aufgeben();
      gesteStart();
      return;
    }
    if (strich) return;
    const w = werkzeug();
    schritt = { vorher: ebene.striche.slice() };
    if (w.art === "radierer" || w.art === "strichradierer") { strich = "radierer"; radierSchritt(e); return; }
    strich = { f: w.farbe, b: w.staerke, p: punkt(e, ink) };
  });

  ink.addEventListener("pointermove", e => {
    const z = zeiger.get(e.pointerId);
    if (z) { z.x = e.clientX; z.y = e.clientY; }
    if (geste) { if (z && z.typ === "touch") gesteBewegen(); return; }
    if (!strich) return;
    if (strich === "radierer") { radierSchritt(e); return; }
    const ereignisse = e.getCoalescedEvents ? e.getCoalescedEvents() : [e];
    const ctx = ink.getContext("2d");
    for (const ev of ereignisse) {
      const [x, y] = punkt(ev, ink);
      const n = strich.p.length;
      if (Math.abs(x - strich.p[n - 2]) + Math.abs(y - strich.p[n - 1]) < 8) continue;
      strich.p.push(x, y);
    }
    zeichneEbene(ebene);
    strichZeichnen(ctx, strich, ink.width, ink.height);
  });

  const ende = e => {
    zeiger.delete(e.pointerId);
    if (geste) {
      if (!finger().length) geste = null; else gesteStart();
      return;
    }
    if (!strich) return;
    if (strich !== "radierer") ebene.striche.push(strich);
    if (schritt && JSON.stringify(schritt.vorher) !== JSON.stringify(ebene.striche)) {
      verlauf.push({ ebene, vorher: schritt.vorher });
      speichernSpaeter(ebene);
    }
    strich = null; schritt = null;
    zeichneEbene(ebene);
  };
  ink.addEventListener("pointerup", ende);
  ink.addEventListener("pointercancel", ende);
  ink.addEventListener("pointerleave", e => { if (strich === "radierer" && e.pointerType === "mouse") zeichneEbene(ebene); });
}

function speichernSpaeter(ebene) {
  const schluessel = `${ebene.sid}:${ebene.nr}`;
  clearTimeout(speicherTimer[schluessel]);
  speicherTimer[schluessel] = setTimeout(async () => {
    const striche = ebene.striche.slice();
    daten.notizen = daten.notizen || {};
    const s = (daten.notizen[ebene.sid] = daten.notizen[ebene.sid] || {});
    s[ebene.nr] = { striche, zeit: Date.now() / 1000 };
    await notizSpeichern(ebene.sid, ebene.nr, striche);   // sofort auf dem Gerät, zum Server sobald möglich
  }, 700);
}

function stiftAn() {
  if (!gezeigt[pos] || !gezeigt[pos].k) return;
  el.classList.add("zeichnen", "zeige-leiste");
  $("[data-werkzeuge]").hidden = false;
  $("[data-stift]").setAttribute("aria-pressed", "true");
}

function stiftAus() {
  el.classList.remove("zeichnen");
  $("[data-werkzeuge]").hidden = true;
  $("[data-stift]").setAttribute("aria-pressed", "false");
  zoomZurueck();
}

$("[data-stift]").addEventListener("click", e => {
  e.stopPropagation();
  el.classList.contains("zeichnen") ? stiftAus() : stiftAn();
});
$("[data-stift-aus]").addEventListener("click", e => { e.stopPropagation(); stiftAus(); });
$("[data-zoom-zurueck]").addEventListener("click", e => { e.stopPropagation(); zoomZurueck(); });
$("[data-rueckgaengig]").addEventListener("click", e => {
  e.stopPropagation();
  while (verlauf.length) {
    const { ebene, vorher } = verlauf.pop();
    if ([...ebenen.values()].includes(ebene)) {
      ebene.striche = vorher;
      zeichneEbene(ebene);
      speichernSpaeter(ebene);
      return;
    }
  }
});

// ------------------------------------------------------------------ Bedienung

$("[data-zur-liste]").addEventListener("click", e => { e.stopPropagation(); schliessen(); });
$("[data-inhalt-auf]").addEventListener("click", e => { e.stopPropagation(); inhaltZeigen(); });
$$("[data-stueck]").forEach(b => b.addEventListener("click", e => {
  e.stopPropagation(); stueck(pos + +b.dataset.stueck);
}));
$$("[data-blaettern]").forEach(b => b.addEventListener("click", e => {
  e.stopPropagation(); streifen.blaettern(+b.dataset.blaettern);
}));
$("[data-einpassen]").addEventListener("click", e => {
  e.stopPropagation();
  einpassenSetzen(!einpassen);
  requestAnimationFrame(() => streifen.zuBlatt(streifen.aktuell, false));
});
$("[data-echtes-vollbild]").addEventListener("click", e => {
  e.stopPropagation();
  const d = document.documentElement;
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  else if (d.requestFullscreen) d.requestFullscreen({ navigationUI: "hide" }).catch(() => {});
  else if (d.webkitRequestFullscreen) d.webkitRequestFullscreen();
});
$("[data-wahl]").addEventListener("change", async e => {
  const st = mappe.stuecke[pos], id = +e.target.value;
  if (fuer) { ansehen[st.id] = id; aufbauen(); return; }   // nur ansehen
  const k = st.kandidaten.find(k => k.id === id);
  if (!(await senden("/meine-noten/wahl", { stueck_id: st.id, stimme_id: id }))) {
    alert("Eine andere Stimme wählen geht nur mit Internet.");
    kopfZeigen();
    return;
  }
  // ab jetzt ist das deine Stimme in diesem Stück (auch offline, sobald abgeglichen)
  Object.assign(st, { stimme: k.stimme, stimme_id: k.id, pdf: k.pdf, selbst_gewaehlt: true });
  await datenAendern(d => {
    const m = d.mappen.find(m => m.id === mappe.id), s = m && m.stuecke.find(s => s.id === st.id);
    if (s) Object.assign(s, { stimme: k.stimme, stimme_id: k.id, pdf: k.pdf, selbst_gewaehlt: true });
  });
  aufbauen();
  holen();
});
$("[data-vertretung]").addEventListener("change", e => {
  fuer = e.target.value;
  Object.keys(ansehen).forEach(k => delete ansehen[k]);
  el.classList.toggle("vertretung", !!fuer);
  history.replaceState(history.state, "", adresse());
  aufbauen();
});
// Mitte tippen blendet die Leiste aus – Escape schließt die Mappe
document.addEventListener("keydown", e => {
  if (el.hidden || e.target.closest("input, select, textarea")) return;
  if (e.key === "Escape") {
    if ($("[data-inhalt-panel]").hidden) schliessen(); else $("[data-inhalt-panel]").hidden = true;
    return;
  }
  if (e.key === "f" || e.key === "/") { e.preventDefault(); $("[data-inhalt-panel]").hidden = true; inhaltZeigen(); }
});

function ausAdresse() {
  const m = location.hash.match(/^#mappe-(\d+)(?:\/stueck-(\d+))?(?:\/fuer-(\d+))?/);
  if (m && daten) oeffnen(+m[1], m[3] || "", m[2] ? +m[2] : null, false);
  else if (!m && !el.hidden) schliessen(false);
}
window.addEventListener("popstate", ausAdresse);
window.addEventListener("online", () => { erreichbar = null; netzZeigen(); holen(); });
window.addEventListener("offline", () => { erreichbar = false; netzZeigen(); });
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") holen(); });
setInterval(() => { if (navigator.onLine) holen(); }, 5 * 60 * 1000);

// ------------------------------------------------------------------ Start

abmeldenVorbereiten();
if (moeglich()) {
  navigator.serviceWorker.register("/sw.js", { scope: "/" });
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
}
daten = await gespeicherteDaten();
mappenZeigen();
standZeigen();
netzZeigen();
if (daten) ausAdresse();
const vorher = !!daten;
await holen();
if (!vorher && daten) ausAdresse();
