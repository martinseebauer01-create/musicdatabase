// Notenbild einer MusicXML anzeigen (OpenSheetMusicDisplay) und typische Erkennungsfehler direkt korrigieren:
// Note antippen -> Tonhöhe, Vorzeichen, Notenwert, Punkt, Triole, Pause/Note, entfernen, einfügen.
// Bearbeitet wird die MusicXML selbst (DOM); nach jeder Änderung wird neu gezeichnet und der Rhythmus geprüft.

const STUFEN = ["C", "D", "E", "F", "G", "A", "B"];
const HALBTON = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
const WERTE = { whole: 4, half: 2, quarter: 1, eighth: 0.5, "16th": 0.25, "32nd": 0.125 };   // in Vierteln
const KREUZ_FOLGE = ["F", "C", "G", "D", "A", "E", "B"];

// ------------------------------------------------------------------ MusicXML-Hilfen
const kinder = (el, name) => [...el.children].filter(k => k.tagName === name);
const kind = (el, name) => kinder(el, name)[0] || null;
const text = (el, name) => { const k = kind(el, name); return k ? k.textContent.trim() : ""; };

function neu(doc, name, inhalt) {
  const e = doc.createElement(name);
  if (inhalt !== undefined) e.textContent = String(inhalt);
  return e;
}

// Elemente in der Reihenfolge einfügen, die MusicXML für <note> vorschreibt
const NOTE_REIHENFOLGE = ["grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie", "instrument",
  "footnote", "level", "voice", "type", "dot", "accidental", "time-modification", "stem", "notehead",
  "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen"];
function einordnen(note, el) {
  const rang = NOTE_REIHENFOLGE.indexOf(el.tagName);
  const danach = [...note.children].find(k => NOTE_REIHENFOLGE.indexOf(k.tagName) > rang);
  note.insertBefore(el, danach || null);
}

function teile(doc) { return kinder(doc.documentElement, "part"); }

// Gültige Angaben (divisions, Taktart, Tonart, Schlüssel) am Anfang jedes Takts eines Teils
function taktAngaben(part) {
  let div = 1, schlaege = 4, schlagart = 4, quinten = 0, schluessel = "G";
  return kinder(part, "measure").map(takt => {
    for (const a of kinder(takt, "attributes")) {
      if (text(a, "divisions")) div = Number(text(a, "divisions")) || div;
      const zeit = kind(a, "time");
      if (zeit && text(zeit, "beats")) {
        schlaege = text(zeit, "beats").split("+").reduce((s, x) => s + Number(x), 0) || schlaege;
        schlagart = Number(text(zeit, "beat-type")) || schlagart;
      }
      const ton = kind(a, "key");
      if (ton && text(ton, "fifths") !== "") quinten = Number(text(ton, "fifths"));
      const sch = kind(a, "clef");
      if (sch && text(sch, "sign")) schluessel = text(sch, "sign");
    }
    return { takt, div, schlaege, schlagart, quinten, schluessel };
  });
}

// Einsätze (in Ganzen) aller Noten eines Takts, wie OpenSheetMusicDisplay sie zählt
function einsaetze(takt, div) {
  const liste = [];
  let pos = 0, letzter = 0;
  for (const e of takt.children) {
    const dauer = Number(text(e, "duration")) || 0;
    if (e.tagName === "note") {
      const grace = !!kind(e, "grace"), akkord = !!kind(e, "chord");
      const einsatz = akkord ? letzter : pos;
      liste.push({ note: e, einsatz: einsatz / (4 * div), stimme: text(e, "voice") || "1", grace });
      if (!akkord && !grace) { letzter = pos; pos += dauer; }
    } else if (e.tagName === "backup") pos -= dauer;
    else if (e.tagName === "forward") pos += dauer;
  }
  return liste;
}

function halbton(note) {
  const p = kind(note, "pitch");
  if (!p) return -1;
  return Number(text(p, "octave")) * 12 + HALBTON[text(p, "step")] + Number(text(p, "alter") || 0);
}

// Takte, deren Notenwerte nicht zur Taktart passen (wie omr_noten.takte_pruefen)
export function rhythmusPruefen(doc) {
  const auffaellig = [];
  for (const part of teile(doc)) {
    for (const { takt, div, schlaege, schlagart } of taktAngaben(part)) {
      const soll = div * 4 * schlaege / schlagart;
      let stand = 0, hoechst = 0;
      for (const e of takt.children) {
        const d = Number(text(e, "duration"));
        if (!text(e, "duration") || Number.isNaN(d)) continue;
        if (e.tagName === "note" && !kind(e, "chord") && !kind(e, "grace")) stand += d;
        else if (e.tagName === "backup") stand -= d;
        else if (e.tagName === "forward") stand += d;
        hoechst = Math.max(hoechst, stand);
      }
      if (takt.getAttribute("implicit") === "yes") continue;
      if (Math.abs(hoechst - soll) > 0.01) auffaellig.push(takt.getAttribute("number") || "?");
    }
  }
  return [...new Set(auffaellig)];
}

// ------------------------------------------------------------------ Anzeige + Editor
export class NotenEditor {
  constructor(ziel, { beimAendern, beimMarkieren } = {}) {
    this.ziel = ziel;
    this.zoom = 0.75;
    this.beimAendern = beimAendern || (() => {});
    this.beimMarkieren = beimMarkieren || (() => {});
    this.bearbeiten = false;
    this.auswahl = null;          // XML-<note>
    this.verlauf = [];            // für Rückgängig: frühere Fassungen (Text)
    this.vorwaerts = [];
    this.geaendert = false;
    this.osmd = new opensheetmusicdisplay.OpenSheetMusicDisplay(ziel, {
      autoResize: false, backend: "svg", drawTitle: false, drawSubtitle: false, drawComposer: false,
      drawLyricist: false, drawPartNames: false, drawMeasureNumbers: true, measureNumberInterval: 1,
      autoBeam: true, autoGenerateMultipleRestMeasuresFromRestMeasures: false,
    });
    ziel.addEventListener("click", e => this.tippen(e));
  }

  async laden(xml) {
    this.doc = new DOMParser().parseFromString(xml, "application/xml");
    if (this.doc.querySelector("parsererror")) throw new Error("ungültige MusicXML");
    await this.zeichnen();
  }

  text() {
    const s = new XMLSerializer().serializeToString(this.doc);
    return s.startsWith("<?xml") ? s : '<?xml version="1.0" encoding="UTF-8"?>\n' + s;
  }

  async zeichnen() {
    const rahmen = this.ziel.parentElement;
    const oben = rahmen.scrollTop;
    await this.osmd.load(this.text());
    this.neuZeichnen();
    rahmen.scrollTop = oben;
  }

  neuZeichnen() {
    this.osmd.zoom = this.zoom;
    this.osmd.render();
    this.zuordnen();
    this.auffaellig = rhythmusPruefen(this.doc);
    this.markieren();
    this.auswahlZeigen();
  }

  // Gezeichnete Noten den <note>-Elementen zuordnen (Takt, Stimme, Einsatz, Tonhöhe)
  zuordnen() {
    this.gezeichnet = [];       // {note (XML), gn (OSMD)}
    const part = teile(this.doc)[0];
    if (!part) return;
    const angaben = taktAngaben(part);
    const liste = this.osmd.GraphicSheet.MeasureList;
    angaben.forEach(({ takt, div }, i) => {
      const spalte = liste[i];
      if (!spalte) return;
      const xmlGruppen = {};
      for (const x of einsaetze(takt, div)) {
        if (x.grace) continue;
        const k = x.stimme + "|" + x.einsatz.toFixed(5);
        (xmlGruppen[k] = xmlGruppen[k] || []).push(x.note);
      }
      const osmdGruppen = {};
      for (const gm of spalte) {
        if (!gm || gm.ParentStaff?.ParentInstrument !== this.osmd.Sheet.Instruments[0]) continue;
        for (const se of gm.staffEntries) {
          for (const gve of se.graphicalVoiceEntries) {
            const ve = gve.parentVoiceEntry;
            if (ve.IsGrace) continue;
            const k = String(ve.ParentVoice.VoiceId) + "|" + se.relInMeasureTimestamp.RealValue.toFixed(5);
            for (const gn of gve.notes) (osmdGruppen[k] = osmdGruppen[k] || []).push(gn);
          }
        }
      }
      for (const k in xmlGruppen) {
        const xs = xmlGruppen[k].slice().sort((a, b) => halbton(a) - halbton(b));
        const os = (osmdGruppen[k] || []).slice().sort((a, b) =>
          (a.sourceNote.Pitch ? a.sourceNote.Pitch.getHalfTone() : -1) - (b.sourceNote.Pitch ? b.sourceNote.Pitch.getHalfTone() : -1));
        xs.forEach((note, j) => { if (os[j]) this.gezeichnet.push({ note, gn: os[j] }); });
      }
    });
  }

  kasten(gn) {
    const r0 = this.ziel.getBoundingClientRect();
    const g = gn.getSVGGElement ? gn.getSVGGElement() : null;
    if (g && g.getBoundingClientRect) {
      const r = g.getBoundingClientRect();
      if (r.width) return { x: r.left - r0.left, y: r.top - r0.top, b: r.width, h: r.height };
    }
    const svg = this.ziel.querySelector("svg").getBoundingClientRect();
    const f = 10 * this.osmd.zoom, ps = gn.PositionAndShape;
    return { x: svg.left - r0.left + (ps.AbsolutePosition.x + ps.BorderLeft) * f,
             y: svg.top - r0.top + (ps.AbsolutePosition.y + ps.BorderTop) * f,
             b: (ps.BorderRight - ps.BorderLeft) * f, h: (ps.BorderBottom - ps.BorderTop) * f };
  }

  markieren() {
    this.ziel.querySelectorAll(".takt-markierung").forEach(m => m.remove());
    this.kaesten = {};
    const svg = this.ziel.querySelector("svg");
    if (!svg || !this.auffaellig.length) { this.beimMarkieren(this.auffaellig); return; }
    const set = new Set(this.auffaellig);
    const r0 = this.ziel.getBoundingClientRect(), r1 = svg.getBoundingClientRect();
    const f = 10 * this.osmd.zoom;
    for (const spalte of this.osmd.GraphicSheet.MeasureList) {
      for (const m of spalte) {
        if (!m || !set.has(String(m.MeasureNumber))) continue;
        const ps = m.PositionAndShape;
        const k = document.createElement("div");
        k.className = "takt-markierung";
        k.title = "Takt " + m.MeasureNumber + ": rhythmisch auffällig";
        k.style.left = r1.left - r0.left + (ps.AbsolutePosition.x + ps.BorderLeft) * f + "px";
        k.style.top = r1.top - r0.top + (ps.AbsolutePosition.y + ps.BorderTop - 1) * f + "px";
        k.style.width = (ps.BorderRight - ps.BorderLeft) * f + "px";
        k.style.height = (ps.BorderBottom - ps.BorderTop + 2) * f + "px";
        this.ziel.appendChild(k);
        this.kaesten[m.MeasureNumber] = this.kaesten[m.MeasureNumber] || k;
      }
    }
    this.beimMarkieren(this.auffaellig);
  }

  // ---------------------------------------------------------------- Auswahl
  tippen(e) {
    if (!this.bearbeiten) return;
    const r0 = this.ziel.getBoundingClientRect();
    const x = e.clientX - r0.left, y = e.clientY - r0.top;
    let beste = null, abstand = 18;           // höchstens 18 px daneben
    for (const z of this.gezeichnet) {
      const k = this.kasten(z.gn);
      const dx = Math.max(k.x - x, 0, x - (k.x + k.b)), dy = Math.max(k.y - y, 0, y - (k.y + k.h));
      const d = Math.hypot(dx, dy);
      if (d < abstand) { abstand = d; beste = z.note; }
    }
    this.waehlen(beste);
  }

  waehlen(note) {
    this.auswahl = note;
    this.auswahlZeigen();
    this.beimAendern();
  }

  auswahlZeigen() {
    this.ziel.querySelectorAll(".noten-auswahl").forEach(m => m.remove());
    if (!this.auswahl) return;
    if (!this.auswahl.isConnected) { this.auswahl = null; return; }
    const z = this.gezeichnet.find(z => z.note === this.auswahl);
    if (!z) return;
    const k = this.kasten(z.gn);
    const m = document.createElement("div");
    m.className = "noten-auswahl";
    Object.assign(m.style, { left: k.x - 4 + "px", top: k.y - 4 + "px", width: k.b + 8 + "px", height: k.h + 8 + "px" });
    this.ziel.appendChild(m);
  }

  // Nächste/vorige Note in Lese-Reihenfolge
  blaettern(richtung) {
    const alleNoten = this.gezeichnet.map(z => z.note);
    const reihenfolge = [...this.doc.getElementsByTagName("note")].filter(n => alleNoten.includes(n));
    const i = reihenfolge.indexOf(this.auswahl);
    const neuIndex = i < 0 ? 0 : Math.min(reihenfolge.length - 1, Math.max(0, i + richtung));
    this.waehlen(reihenfolge[neuIndex] || null);
    const z = this.gezeichnet.find(z => z.note === this.auswahl);
    if (z) {
      const k = this.kasten(z.gn), rahmen = this.ziel.parentElement;
      if (k.y < rahmen.scrollTop || k.y > rahmen.scrollTop + rahmen.clientHeight - 60)
        rahmen.scrollTo({ top: k.y - 80, behavior: "smooth" });
    }
  }

  // Beschreibung der gewählten Note für die Werkzeugleiste
  info() {
    const n = this.auswahl;
    if (!n) return null;
    const takt = n.parentElement;
    const p = kind(n, "pitch");
    return {
      takt: takt.getAttribute("number"),
      pause: !!kind(n, "rest"),
      name: p ? text(p, "step") + ({ "-1": "b", "1": "#", "-2": "bb", "2": "##" }[text(p, "alter")] || "") + text(p, "octave") : "Pause",
      wert: text(n, "type") || "",
      punkte: kinder(n, "dot").length,
      triole: !!kind(n, "time-modification"),
      vorzeichen: p ? Number(text(p, "alter") || 0) : null,
      akkord: !!kind(n, "chord") || (n.nextElementSibling && n.nextElementSibling.tagName === "note" && !!kind(n.nextElementSibling, "chord")),
    };
  }

  // ---------------------------------------------------------------- Änderungen
  async aendern(fn) {
    if (!this.auswahl) return;
    const vorher = this.text();
    const takt = this.auswahl.parentElement;
    const ergebnis = fn(this.auswahl);
    if (ergebnis === false) return;
    if (ergebnis === null) this.auswahl = null;
    else if (ergebnis && ergebnis.tagName) this.auswahl = ergebnis;
    this.verlauf.push(vorher);
    if (this.verlauf.length > 100) this.verlauf.shift();
    this.vorwaerts = [];
    this.geaendert = true;
    this.taktBalkenLoesen(takt);
    await this.zeichnen();
    this.beimAendern();
  }

  async rueckgaengig() { await this.zurueckSpringen(this.verlauf, this.vorwaerts); }
  async wiederholen() { await this.zurueckSpringen(this.vorwaerts, this.verlauf); }
  async zurueckSpringen(von, nach) {
    if (!von.length) return;
    const pfad = this.auswahl ? this.pfad(this.auswahl) : null;
    nach.push(this.text());
    this.doc = new DOMParser().parseFromString(von.pop(), "application/xml");
    this.auswahl = pfad ? this.ausPfad(pfad) : null;
    this.geaendert = true;
    await this.zeichnen();
    this.beimAendern();
  }
  pfad(note) {
    const takt = note.parentElement, part = takt.parentElement;
    return [teile(this.doc).indexOf(part), kinder(part, "measure").indexOf(takt), kinder(takt, "note").indexOf(note)];
  }
  ausPfad([p, t, n]) {
    const part = teile(this.doc)[p];
    const takt = part && kinder(part, "measure")[t];
    return (takt && kinder(takt, "note")[n]) || null;
  }

  angaben(note) {
    const takt = note.parentElement;
    return taktAngaben(takt.parentElement).find(a => a.takt === takt);
  }

  // Balken im geänderten Takt neu setzen lassen (autoBeam), statt falsche alte Balken zu behalten
  taktBalkenLoesen(takt) {
    if (!takt) return;
    [...takt.getElementsByTagName("beam")].forEach(b => b.remove());
  }

  tonartVorzeichen(note, stufe) {
    const q = this.angaben(note).quinten;
    if (q > 0 && KREUZ_FOLGE.slice(0, q).includes(stufe)) return 1;
    if (q < 0 && KREUZ_FOLGE.slice().reverse().slice(0, -q).includes(stufe)) return -1;
    return 0;
  }

  setzeVorzeichen(note, alter, zeigen) {
    const p = kind(note, "pitch");
    let a = kind(p, "alter");
    if (alter) {
      if (!a) { a = neu(this.doc, "alter"); p.insertBefore(a, kind(p, "octave")); }
      a.textContent = String(alter);
    } else if (a) a.remove();
    const alt = kind(note, "accidental");
    if (alt) alt.remove();
    if (zeigen) einordnen(note, neu(this.doc, "accidental", { "-1": "flat", "0": "natural", "1": "sharp" }[String(alter)]));
  }

  // Tonhöhe um Stufen verschieben (Tonart wird beachtet)
  tonhoehe(schritte) {
    return this.aendern(n => {
      const p = kind(n, "pitch");
      if (!p) return false;
      let i = STUFEN.indexOf(text(p, "step")) + schritte, okt = Number(text(p, "octave"));
      okt += Math.floor(i / 7);
      i = ((i % 7) + 7) % 7;
      kind(p, "step").textContent = STUFEN[i];
      kind(p, "octave").textContent = String(okt);
      this.setzeVorzeichen(n, this.tonartVorzeichen(n, STUFEN[i]), false);
    });
  }

  vorzeichen(alter) {
    return this.aendern(n => {
      const p = kind(n, "pitch");
      if (!p) return false;
      const jetzt = Number(text(p, "alter") || 0), tonart = this.tonartVorzeichen(n, text(p, "step"));
      if (jetzt === alter && kind(n, "accidental")) this.setzeVorzeichen(n, tonart, false);   // nochmal: zurück zur Tonart
      else this.setzeVorzeichen(n, alter, true);
    });
  }

  // Alle Noten eines Akkords (gewählte Note + Akkordtöne)
  akkord(note) {
    let haupt = note;
    while (kind(haupt, "chord") && haupt.previousElementSibling) haupt = haupt.previousElementSibling;
    const liste = [haupt];
    let n = haupt.nextElementSibling;
    while (n && n.tagName === "note" && kind(n, "chord")) { liste.push(n); n = n.nextElementSibling; }
    return liste;
  }

  // divisions eines Teils so vergrößern, dass die Dauer ganzzahlig wird
  teilerAnpassen(note, viertel) {
    const part = note.parentElement.parentElement;
    let div = this.angaben(note).div, faktor = 1;
    while (Math.abs(div * faktor * viertel - Math.round(div * faktor * viertel)) > 1e-6 && faktor < 48) faktor++;
    if (faktor > 1) {
      for (const d of part.getElementsByTagName("divisions")) d.textContent = String(Number(d.textContent) * faktor);
      for (const d of part.getElementsByTagName("duration")) d.textContent = String(Math.round(Number(d.textContent) * faktor));
      div *= faktor;
    }
    return div;
  }

  dauerSetzen(note, typ, punkte, triole) {
    let viertel = WERTE[typ] * (punkte === 1 ? 1.5 : punkte === 2 ? 1.75 : 1);
    if (triole) viertel = viertel * 2 / 3;
    const div = this.teilerAnpassen(note, viertel);
    for (const n of this.akkord(note)) {
      let t = kind(n, "type");
      if (!t) { t = neu(this.doc, "type"); einordnen(n, t); }
      t.textContent = typ;
      kinder(n, "dot").forEach(d => d.remove());
      for (let i = 0; i < punkte; i++) einordnen(n, neu(this.doc, "dot"));
      kind(n, "duration").textContent = String(Math.round(div * viertel));
      if (kind(n, "rest") && kind(n, "rest").getAttribute("measure") === "yes") kind(n, "rest").removeAttribute("measure");
    }
  }

  notenwert(typ) {
    return this.aendern(n => {
      this.dauerSetzen(n, typ, kinder(n, "dot").length, !!kind(n, "time-modification"));
    });
  }

  punkt() {
    return this.aendern(n => {
      const typ = text(n, "type") || "quarter";
      this.dauerSetzen(n, typ, kinder(n, "dot").length ? 0 : 1, !!kind(n, "time-modification"));
    });
  }

  // Triole aus der gewählten und den zwei folgenden Noten derselben Stimme (oder Triole auflösen)
  triole() {
    return this.aendern(n => {
      const stimme = text(n, "voice") || "1";
      const folge = [...n.parentElement.children].filter(e => e.tagName === "note" && !kind(e, "chord") &&
        !kind(e, "grace") && (text(e, "voice") || "1") === stimme);
      const haupt = this.akkord(n)[0];
      let i = folge.indexOf(haupt);
      if (kind(haupt, "time-modification")) {                 // auflösen: ganze Gruppe
        while (i > 0 && kind(folge[i - 1], "time-modification") && !this.tupletTyp(folge[i], "start")) i--;
        const gruppe = [];
        for (let j = i; j < folge.length && kind(folge[j], "time-modification"); j++) {
          gruppe.push(folge[j]);
          if (this.tupletTyp(folge[j], "stop")) break;
        }
        for (const g of gruppe) {
          for (const a of this.akkord(g)) {
            kind(a, "time-modification")?.remove();
            this.tupletEntfernen(a);
          }
          this.dauerSetzen(g, text(g, "type") || "eighth", kinder(g, "dot").length, false);
        }
        return;
      }
      const gruppe = folge.slice(i, i + 3);
      if (gruppe.length < 3) { alert("Für eine Triole braucht es drei Noten im selben Takt."); return false; }
      gruppe.forEach((g, j) => {
        for (const a of this.akkord(g)) {
          kind(a, "time-modification")?.remove();
          const tm = neu(this.doc, "time-modification");
          tm.append(neu(this.doc, "actual-notes", 3), neu(this.doc, "normal-notes", 2));
          einordnen(a, tm);
        }
        this.dauerSetzen(g, text(g, "type") || "eighth", kinder(g, "dot").length, true);
        if (j === 0 || j === 2) {
          let no = kind(g, "notations");
          if (!no) { no = neu(this.doc, "notations"); einordnen(g, no); }
          const tu = neu(this.doc, "tuplet");
          tu.setAttribute("type", j === 0 ? "start" : "stop");
          if (j === 0) tu.setAttribute("bracket", "yes");
          no.appendChild(tu);
        }
      });
    });
  }
  tupletTyp(n, typ) {
    const no = kind(n, "notations");
    return !!(no && kinder(no, "tuplet").some(t => t.getAttribute("type") === typ));
  }
  tupletEntfernen(n) {
    const no = kind(n, "notations");
    if (!no) return;
    kinder(no, "tuplet").forEach(t => t.remove());
    if (!no.children.length) no.remove();
  }

  // Note <-> Pause
  pauseUmschalten() {
    return this.aendern(n => {
      if (kind(n, "rest")) {
        const sch = this.angaben(n).schluessel;
        const [stufe, okt] = sch === "F" ? ["D", 3] : sch === "C" ? ["C", 4] : ["B", 4];
        const p = neu(this.doc, "pitch");
        p.append(neu(this.doc, "step", stufe), neu(this.doc, "octave", okt));
        kind(n, "rest").replaceWith(p);
        if (!kind(n, "type")) einordnen(n, neu(this.doc, "type", "quarter"));
        const a = this.tonartVorzeichen(n, stufe);
        if (a) this.setzeVorzeichen(n, a, false);
        return;
      }
      const gruppe = this.akkord(n);
      gruppe.slice(1).forEach(g => g.remove());                   // Akkordtöne fallen weg
      const h = gruppe[0];
      kind(h, "pitch").replaceWith(neu(this.doc, "rest"));
      for (const name of ["accidental", "stem", "notehead", "tie", "beam"]) kinder(h, name).forEach(e => e.remove());
      const no = kind(h, "notations");
      if (no) { kinder(no, "tied").forEach(e => e.remove()); kinder(no, "slur").forEach(e => e.remove()); if (!no.children.length) no.remove(); }
      return h;
    });
  }

  // Note ganz entfernen (z. B. doppelt erkannt); Akkordton: nur diesen Ton
  entfernen() {
    return this.aendern(n => {
      const naechste = n.nextElementSibling;
      if (!kind(n, "chord") && naechste && naechste.tagName === "note" && kind(naechste, "chord")) {
        kind(naechste, "chord").remove();       // nächster Akkordton wird zur Hauptnote
        n.remove();
        return naechste;
      }
      let ziel = n.previousElementSibling;
      while (ziel && ziel.tagName !== "note") ziel = ziel.previousElementSibling;
      n.remove();
      return ziel || null;
    });
  }

  // Kopie der Note dahinter einfügen
  einfuegen() {
    return this.aendern(n => {
      const gruppe = this.akkord(n);
      const kopie = gruppe[0].cloneNode(true);
      kind(kopie, "chord")?.remove();
      for (const name of ["tie", "beam", "lyric"]) kinder(kopie, name).forEach(e => e.remove());
      const no = kind(kopie, "notations");
      if (no) no.remove();
      gruppe[gruppe.length - 1].after(kopie);
      return kopie;
    });
  }

  // Akkordton (Terz darüber) hinzufügen
  akkordton() {
    return this.aendern(n => {
      if (!kind(n, "pitch")) return false;
      const gruppe = this.akkord(n);
      const oben = gruppe.reduce((a, b) => (halbton(b) > halbton(a) ? b : a));
      const ton = oben.cloneNode(true);
      for (const name of ["tie", "beam", "lyric", "notations", "accidental"]) kinder(ton, name).forEach(e => e.remove());
      if (!kind(ton, "chord")) einordnen(ton, neu(this.doc, "chord"));
      gruppe[gruppe.length - 1].after(ton);
      const p = kind(ton, "pitch");
      let i = STUFEN.indexOf(text(p, "step")) + 2, okt = Number(text(p, "octave")) + Math.floor(i / 7);
      i %= 7;
      kind(p, "step").textContent = STUFEN[i];
      kind(p, "octave").textContent = String(okt);
      this.setzeVorzeichen(ton, this.tonartVorzeichen(ton, STUFEN[i]), false);
      return ton;
    });
  }
}
