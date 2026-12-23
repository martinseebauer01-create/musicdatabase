// Seitenstreifen einer Mappe: alle Seiten aller Stücke nebeneinander – wischen wie in einer Bildergalerie,
// über das Stückende hinweg ohne Unterbrechung. Gezeigt werden fertige Seitenbilder (bilder.js); nur die Seiten
// um die aktuelle herum werden geladen, weiter entfernte wieder freigegeben (Speicher auf Tablets).
import { info, infoSofort, infoMerken, seite } from "/static/bilder.js";

const A4 = [595, 842];
const VORLADEN = [0, 1, -1, 2, -2, 3];       // in dieser Reihenfolge um die aktuelle Seite herum
const FREIGEBEN_AB = 7;                      // Seiten, die weiter weg sind, werden aus dem Speicher genommen

export class Streifen {
  // optionen: position(stueck, seite, seitenImStueck), seiteBereit(rahmen, stueck, nr), seiteWeg(stueck, nr),
  //           rand(richtung), mitte()
  constructor(el, optionen) {
    this.el = el;
    this.o = optionen;
    this.seiten = el.querySelector(".noten-seiten");
    this.seiten.classList.add("streifen");
    this.gruppen = [];
    this.blaetter = [];
    this.aktuell = 0;
    this.seiten.addEventListener("scroll", () => {
      if (this.rahmenWartet) return;
      this.rahmenWartet = true;
      requestAnimationFrame(() => { this.rahmenWartet = false; this.positionPruefen(); });
    }, { passive: true });
    this.seiten.addEventListener("click", e => this.tippen(e));
    // Über die erste/letzte Seite hinaus wischen: Hinweis „Anfang/Ende der Mappe“
    let start = null;
    this.seiten.addEventListener("touchstart", e => {
      start = e.touches.length === 1 && !el.classList.contains("zeichnen")
        ? { x: e.touches[0].clientX, y: e.touches[0].clientY, i: this.aktuell } : null;
    }, { passive: true });
    this.seiten.addEventListener("touchend", e => {
      if (!start) return;
      const t = e.changedTouches[0], dx = t.clientX - start.x, dy = t.clientY - start.y;
      if (Math.abs(dx) > 70 && Math.abs(dx) > 1.5 * Math.abs(dy)) {
        if (dx < 0 && start.i >= this.blaetter.length - 1) this.o.rand(1);
        else if (dx > 0 && start.i <= 0) this.o.rand(-1);
      }
      start = null;
    }, { passive: true });
    document.addEventListener("keydown", e => this.taste(e));
    new ResizeObserver(() => this.zuBlatt(this.aktuell, false)).observe(this.seiten);
  }

  get breite() { return this.seiten.clientWidth || 1; }

  // stuecke: [{url: pdf oder null, leer: Text, wenn es keine Stimme gibt}]
  setze(stuecke) {
    this.alleFreigeben();
    this.gruppen = stuecke.map(s => ({ url: s.url, leer: s.leer, seiten: this.groessen(s.url), blaetter: [] }));
    this.neuAufbauen();
    this.gruppen.forEach((g, i) => this.infoHolen(i));
  }

  // Ein Stück bekommt andere Noten (andere Stimme, Vertretung) – die Position bleibt
  ersetze(i, url, leer) {
    const g = this.gruppen[i];
    if (!g || (g.url === url && g.leer === leer)) return;
    const auf = this.blattInfo(this.aktuell);
    g.blaetter.forEach(b => this.freigeben(b));
    Object.assign(g, { url, leer, seiten: this.groessen(url) });
    this.neuAufbauen(auf);
    this.infoHolen(i);
  }

  groessen(url) {
    const i = url && infoSofort(url);
    return i ? i.seiten : [A4];
  }

  async infoHolen(i) {
    const g = this.gruppen[i], url = g && g.url;
    if (!url) return;
    try {
      const inf = await infoMerken(url);
      if (this.gruppen[i] !== g || g.url !== url) return;
      if (JSON.stringify(inf.seiten) === JSON.stringify(g.seiten)) return;
      const auf = this.blattInfo(this.aktuell);
      g.blaetter.forEach(b => this.freigeben(b));
      g.seiten = inf.seiten;
      this.neuAufbauen(auf);
    } catch (e) { /* PDF nicht erreichbar – Platzhalter bleibt mit Hinweis */ }
  }

  // Blätter neu anlegen; auf = {stueck, seite}, auf dem man danach wieder stehen soll
  neuAufbauen(auf = null) {
    this.blaetter = [];
    const teile = [];
    this.gruppen.forEach((g, gi) => {
      g.blaetter = (g.url ? g.seiten : [A4]).map(([b, h], nr) => {
        const blatt = document.createElement("div");
        blatt.className = "noten-blatt";
        const rahmen = document.createElement("div");
        rahmen.className = "seiten-rahmen" + (g.url ? "" : " leer");
        rahmen.style.setProperty("--r", (b / h).toFixed(4));
        const hinweis = document.createElement("div");
        hinweis.className = "noten-platzhalter";
        hinweis.textContent = g.url ? "" : (g.leer || "Keine Noten");
        rahmen.append(hinweis);
        blatt.append(rahmen);
        Object.assign(blatt, { _gruppe: gi, _nr: nr + 1, _rahmen: rahmen, _geladen: false });
        this.blaetter.push(blatt);
        teile.push(blatt);
        return blatt;
      });
    });
    this.seiten.replaceChildren(...teile);
    const ziel = auf ? this.index(auf.stueck, auf.seite) : Math.min(this.aktuell, this.blaetter.length - 1);
    this.aktuell = -1;
    this.zuBlatt(Math.max(0, ziel), false);
    this.positionPruefen(true);
  }

  index(stueck, seite = 1) {
    const g = this.gruppen[stueck];
    if (!g) return 0;
    const b = g.blaetter[Math.min(Math.max(seite, 1), g.blaetter.length) - 1];
    return this.blaetter.indexOf(b);
  }

  blattInfo(i) {
    const b = this.blaetter[i];
    return b ? { stueck: b._gruppe, seite: b._nr } : null;
  }

  zuBlatt(i, weich = true) {
    i = Math.max(0, Math.min(this.blaetter.length - 1, i));
    const b = this.blaetter[i];
    if (b) b.scrollTop = 0;
    this.seiten.scrollTo({ left: i * this.breite, behavior: weich ? "smooth" : "auto" });
    if (!weich) this.positionPruefen();
  }

  zuStueck(stueck, ende = false, weich = false) {
    const g = this.gruppen[stueck];
    if (!g) return;
    this.zuBlatt(this.index(stueck, ende ? g.blaetter.length : 1), weich);
  }

  positionPruefen(immer = false) {
    const i = Math.max(0, Math.min(this.blaetter.length - 1, Math.round(this.seiten.scrollLeft / this.breite)));
    if (i === this.aktuell && !immer) return;
    this.aktuell = i;
    const b = this.blaetter[i];
    if (!b) return;
    this.o.position(b._gruppe, b._nr, this.gruppen[b._gruppe].blaetter.length);
    this.vorladen();
  }

  vorladen() {
    VORLADEN.forEach(d => this.laden(this.blaetter[this.aktuell + d]));
    this.blaetter.forEach((b, i) => { if (Math.abs(i - this.aktuell) >= FREIGEBEN_AB) this.freigeben(b); });
  }

  async laden(b) {
    if (!b || b._geladen) return;
    const g = this.gruppen[b._gruppe];
    if (!g.url) return;
    b._geladen = true;
    const url = g.url;
    try {
      const quelle = await seite(url, b._nr);
      if (!b._geladen || g.url !== url || !b.isConnected) { URL.revokeObjectURL(quelle); return; }
      const img = new Image();
      img.className = "noten-seite";
      img.alt = `Seite ${b._nr}`;
      img.decoding = "async";
      img.src = quelle;
      await img.decode().catch(() => {});
      if (!b._geladen || !b.isConnected) { URL.revokeObjectURL(quelle); return; }
      b._quelle = quelle;
      b._rahmen.querySelector(".noten-platzhalter").replaceWith(img);
      this.o.seiteBereit(b._rahmen, b._gruppe, b._nr);
    } catch (e) {
      b._geladen = false;
      const h = b._rahmen.querySelector(".noten-platzhalter");
      if (h) h.textContent = navigator.onLine
        ? "Die Noten konnten nicht geladen werden."
        : "Diese Stimme ist ohne Internet nicht verfügbar – gespeichert sind nur deine eigenen Stimmen.";
    }
  }

  freigeben(b) {
    if (!b._geladen) return;
    b._geladen = false;
    if (b._quelle) { URL.revokeObjectURL(b._quelle); b._quelle = null; }
    const img = b._rahmen.querySelector("img");
    if (img) {
      const h = document.createElement("div");
      h.className = "noten-platzhalter";
      img.replaceWith(h);
      this.o.seiteWeg(b._gruppe, b._nr);
    }
    b._rahmen.querySelectorAll(".notiz-ebene").forEach(e => e.remove());
  }

  alleFreigeben() { this.blaetter.forEach(b => this.freigeben(b)); }

  // Weiter: hohe Seite erst nach unten scrollen, dann nächstes Blatt (auch ins nächste Stück)
  blaettern(richtung) {
    const b = this.blaetter[this.aktuell];
    if (!b) return;
    if (richtung > 0 && b.scrollTop + b.clientHeight < b.scrollHeight - 5) {
      b.scrollBy({ top: b.clientHeight * .85, behavior: "smooth" });
    } else if (richtung < 0 && b.scrollTop > 5) {
      b.scrollBy({ top: -b.clientHeight * .85, behavior: "smooth" });
    } else if (this.aktuell + richtung < 0 || this.aktuell + richtung >= this.blaetter.length) {
      this.o.rand(richtung);
    } else {
      this.zuBlatt(this.aktuell + richtung);
    }
  }

  tippen(e) {
    if (this.el.classList.contains("zeichnen") || this.el.hidden) return;
    const r = this.seiten.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width;
    if (x < 1 / 4) this.blaettern(-1);
    else if (x > 3 / 4) this.blaettern(1);
    else this.o.mitte();
  }

  taste(e) {
    if (this.el.hidden || e.target.closest("input, select, textarea")) return;
    if (["ArrowRight", "ArrowDown", "PageDown", " "].includes(e.key)) { e.preventDefault(); this.blaettern(1); }
    else if (["ArrowLeft", "ArrowUp", "PageUp"].includes(e.key)) { e.preventDefault(); this.blaettern(-1); }
  }
}
