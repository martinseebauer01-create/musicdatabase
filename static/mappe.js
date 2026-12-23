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
const verlauf = [];            // für „Zurück“: [{sid, nr, strich}]
let werkzeug = { farbe: "#222", breite: 2.2, radierer: false };
let speicherTimer = {};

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

function zeichneEbene(ebene) {
  const { ink } = ebene, ctx = ink.getContext("2d");
  ctx.clearRect(0, 0, ink.width, ink.height);
  ctx.globalAlpha = .55;                      // Notizen des Kollegen: etwas blasser, nur zum Ansehen
  fremdeNotizen(ebene.sid, ebene.nr).forEach(s => strichZeichnen(ctx, s, ink.width, ink.height));
  ctx.globalAlpha = 1;
  ebene.striche.forEach(s => strichZeichnen(ctx, s, ink.width, ink.height));
}

function punkt(e, ink) {
  const r = ink.getBoundingClientRect();
  return [Math.round(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * 10000),
          Math.round(Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) * 10000)];
}

function stiftAnmelden(ebene) {
  const { ink } = ebene;
  let strich = null;
  const radieren = (e) => {
    const [x, y] = punkt(e, ink);
    const rad = 180;
    const vorher = ebene.striche.length;
    ebene.striche = ebene.striche.filter(s => {
      for (let i = 0; i < s.p.length; i += 2) if (Math.hypot(s.p[i] - x, (s.p[i + 1] - y) * ink.height / ink.width) < rad) return false;
      return true;
    });
    if (ebene.striche.length !== vorher) { zeichneEbene(ebene); speichernSpaeter(ebene); }
  };
  ink.addEventListener("pointerdown", e => {
    if (!el.classList.contains("zeichnen")) return;
    e.preventDefault();
    ink.setPointerCapture(e.pointerId);
    if (werkzeug.radierer) { strich = "radierer"; radieren(e); return; }
    strich = { f: werkzeug.farbe, b: werkzeug.breite, p: punkt(e, ink) };
  });
  ink.addEventListener("pointermove", e => {
    if (!strich) return;
    if (strich === "radierer") { radieren(e); return; }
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
  const ende = () => {
    if (strich && strich !== "radierer") {
      ebene.striche.push(strich);
      verlauf.push({ ebene, strich });
      zeichneEbene(ebene);
      speichernSpaeter(ebene);
    }
    strich = null;
  };
  ink.addEventListener("pointerup", ende);
  ink.addEventListener("pointercancel", ende);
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
}

$("[data-stift]").addEventListener("click", e => {
  e.stopPropagation();
  el.classList.contains("zeichnen") ? stiftAus() : stiftAn();
});
$("[data-stift-aus]").addEventListener("click", e => { e.stopPropagation(); stiftAus(); });
$$("[data-farbe]").forEach(b => b.addEventListener("click", e => {
  e.stopPropagation();
  werkzeug = { farbe: b.dataset.farbe, breite: +b.dataset.breite, radierer: false };
  $$("[data-werkzeuge] button").forEach(x => x.classList.toggle("aktiv", x === b));
}));
$("[data-radierer]").addEventListener("click", e => {
  e.stopPropagation();
  werkzeug = { ...werkzeug, radierer: true };
  $$("[data-werkzeuge] button").forEach(x => x.classList.toggle("aktiv", x === e.currentTarget));
});
$("[data-rueckgaengig]").addEventListener("click", e => {
  e.stopPropagation();
  while (verlauf.length) {
    const { ebene, strich } = verlauf.pop();
    const i = ebene.striche.indexOf(strich);
    if (i >= 0 && [...ebenen.values()].includes(ebene)) {
      ebene.striche.splice(i, 1);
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
