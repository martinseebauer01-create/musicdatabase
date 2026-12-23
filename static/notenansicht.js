// Notenansicht für Tablets: zeichnet PDFs mit PDF.js selbst (eingebettete PDFs zeigen viele
// Tablet-Browser nicht an) und bietet einen Vollbildmodus, in dem man nur die Noten sieht.
// Im Vollbild füllt jede Seite die Bildschirmbreite; ist sie höher als der Bildschirm, scrollt man
// nach unten. Mehrseitige Stücke: nach links/rechts wischen = nächste/vorige Seite.
// Rechts tippen / Pfeil rechts / Bild-ab = weiter (erst nach unten, dann nächste Seite), links = zurück,
// Mitte = Leiste ein-/ausblenden. Funktioniert auch mit Bluetooth-Blätterpedalen.

const PDFJS = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/";
let pdfjs = null;

export async function ladePdfjs() {
  if (!pdfjs) {
    pdfjs = await import(PDFJS + "pdf.min.mjs");
    pdfjs.GlobalWorkerOptions.workerSrc = PDFJS + "pdf.worker.min.mjs";
  }
  return pdfjs;
}

export class Notenansicht {
  // optionen.amRand(richtung): weiterblättern über die erste/letzte Seite hinaus (Mappe: nächstes Stück)
  // optionen.seiteFertig(blatt, canvas, nr, anzahl): nach dem Zeichnen jeder Seite (z.B. für Notizen)
  constructor(el, optionen = {}) {
    this.el = el;
    this.optionen = optionen;
    this.seiten = el.querySelector(".noten-seiten");
    this.url = null;
    this.lauf = 0;
    this.api = false;
    el.querySelectorAll("[data-vollbild]").forEach(b => b.addEventListener("click", () => this.vollbild(true)));
    el.querySelectorAll("[data-vollbild-aus]").forEach(b =>
      b.addEventListener("click", e => { e.stopPropagation(); this.vollbild(false); }));
    el.querySelectorAll("[data-blaettern]").forEach(b =>
      b.addEventListener("click", e => { e.stopPropagation(); this.blaettern(+b.dataset.blaettern); }));
    this.seiten.addEventListener("click", e => this.tippen(e));
    this.anzeige = document.createElement("div");
    this.anzeige.className = "blatt-anzeige";
    this.anzeige.setAttribute("aria-live", "polite");
    el.append(this.anzeige);
    this.seiten.addEventListener("scroll", () => this.anzeigeAktualisieren(), { passive: true });
    if (optionen.amRand) {
      // Über die letzte Seite hinaus wischen = nächstes Stück (wie Umblättern in einer Mappe)
      let start = null;
      this.seiten.addEventListener("touchstart", e => {
        if (e.touches.length !== 1 || el.classList.contains("zeichnen")) { start = null; return; }
        start = { x: e.touches[0].clientX, y: e.touches[0].clientY, nr: this.blattNr };
      }, { passive: true });
      this.seiten.addEventListener("touchend", e => {
        if (!start) return;
        const t = e.changedTouches[0], dx = t.clientX - start.x, dy = t.clientY - start.y;
        const n = this.seiten.querySelectorAll(".noten-blatt").length;
        if (Math.abs(dx) > 70 && Math.abs(dx) > 1.5 * Math.abs(dy)) {
          if (dx < 0 && start.nr >= n - 1) optionen.amRand(1);
          else if (dx > 0 && start.nr <= 0) optionen.amRand(-1);
        }
        start = null;
      }, { passive: true });
    }
    document.addEventListener("keydown", e => this.taste(e));
    const geaendert = () => {
      const an = document.fullscreenElement || document.webkitFullscreenElement;
      if (!an && this.api) this.vollbild(false);
    };
    document.addEventListener("fullscreenchange", geaendert);
    document.addEventListener("webkitfullscreenchange", geaendert);
  }

  get istVollbild() { return this.el.classList.contains("vollbild"); }

  // start: "ende" = mit der letzten Seite beginnen (zurückblättern aus dem nächsten Stück)
  async zeige(url, erzwingen = false, start = "anfang") {
    if (url === this.url && !erzwingen) return;
    this.url = url;
    const lauf = ++this.lauf;
    this.seiten.replaceChildren();
    if (!url) return;
    const laden = document.createElement("p");
    laden.className = "noten-laden";
    laden.textContent = "Noten werden geladen …";
    this.seiten.append(laden);
    try {
      const lib = await ladePdfjs();
      // selbst laden: so kommt die PDF auch ohne Internet aus dem Gerätespeicher (Service Worker)
      const antwort = await fetch(url, { credentials: "same-origin" });
      if (!antwort.ok) throw new Error("PDF nicht erreichbar");
      const doc = await lib.getDocument({ data: new Uint8Array(await antwort.arrayBuffer()) }).promise;
      if (lauf !== this.lauf) return;
      // Auflösung: scharf auf Tablets, aber sparsam bei vielen Seiten (Speicher)
      const breite = Math.min(doc.numPages > 6 ? 1400 : 2000,
                              Math.max(1200, Math.max(screen.width, screen.height) * (window.devicePixelRatio || 1)));
      for (let i = 1; i <= doc.numPages; i++) {
        const seite = await doc.getPage(i);
        const vp = seite.getViewport({ scale: breite / seite.getViewport({ scale: 1 }).width });
        const c = document.createElement("canvas");
        c.width = Math.round(vp.width);
        c.height = Math.round(vp.height);
        c.className = "noten-seite";
        c.setAttribute("role", "img");
        c.setAttribute("aria-label", `Seite ${i} von ${doc.numPages}`);
        await seite.render({ canvasContext: c.getContext("2d"), viewport: vp }).promise;
        if (lauf !== this.lauf) return;
        if (i === 1) this.seiten.replaceChildren();
        const blatt = document.createElement("div");      // eine Seite = ein "Blatt" zum Wischen
        blatt.className = "noten-blatt";
        const rahmen = document.createElement("div");
        rahmen.className = "seiten-rahmen";
        rahmen.append(c);
        blatt.append(rahmen);
        this.seiten.append(blatt);
        if (this.optionen.seiteFertig) this.optionen.seiteFertig(rahmen, c, i, doc.numPages);
        if (i === 1) this.seiten.scrollTo(0, 0);
      }
      this.el.classList.toggle("mehrseitig", doc.numPages > 1);
      if (start === "ende" && doc.numPages > 1) {
        this.seiten.scrollTo({ left: (doc.numPages - 1) * this.seiten.clientWidth });
      }
      this.anzeigeAktualisieren();
    } catch (e) {
      if (lauf !== this.lauf) return;
      if (this.optionen.amRand) {                 // Mappe: verständliche Meldung statt leerer Fläche
        const p = document.createElement("p");
        p.className = "noten-laden";
        p.textContent = navigator.onLine
          ? "Die Noten konnten nicht geladen werden. Bitte später noch einmal versuchen."
          : "Diese Stimme ist ohne Internet nicht verfügbar – auf dem Gerät gespeichert sind nur deine eigenen Stimmen.";
        this.seiten.replaceChildren(p);
        return;
      }
      // Ohne PDF.js (z.B. offline): eingebettete PDF und Link als Ersatz
      const rahmen = document.createElement("iframe");
      rahmen.className = "vorschau gross";
      rahmen.src = url + "#view=FitH";
      const p = document.createElement("p");
      p.className = "hinweis";
      const a = document.createElement("a");
      a.href = url; a.target = "_blank"; a.textContent = "PDF in neuem Fenster öffnen";
      p.append(a);
      this.seiten.replaceChildren(rahmen, p);
    }
  }

  async vollbild(an) {
    if (an) {
      this.el.classList.add("vollbild");
      document.body.classList.add("hat-vollbild");
      this.kurzZeigen();
      const d = document.documentElement;
      try {
        if (d.requestFullscreen) { await d.requestFullscreen({ navigationUI: "hide" }); this.api = true; }
        else if (d.webkitRequestFullscreen) { d.webkitRequestFullscreen(); this.api = true; }
      } catch (e) { this.api = false; }   // z.B. iPhone: Vollbild nur innerhalb der Seite
      this.zuBlatt(0);
      this.el.dispatchEvent(new CustomEvent("vollbild", { detail: true }));
    } else {
      this.el.classList.remove("vollbild", "zeige-leiste");
      document.body.classList.remove("hat-vollbild");
      const war = this.api;
      this.api = false;
      if (war) {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
        else if (document.webkitFullscreenElement) document.webkitExitFullscreen();
      }
      this.el.dispatchEvent(new CustomEvent("vollbild", { detail: false }));
    }
  }

  // Leiste (Titel, Stimme, Knöpfe) im Vollbild kurz einblenden, z.B. wenn das Stück wechselt
  kurzZeigen(ms = 2500) {
    this.el.classList.add("zeige-leiste");
    clearTimeout(this.leisteTimer);
    this.leisteTimer = setTimeout(() => this.el.classList.remove("zeige-leiste"), ms);
  }

  anzeigeAktualisieren() {
    const n = this.seiten.querySelectorAll(".noten-blatt").length;
    this.anzeige.textContent = n > 1 ? `${this.blattNr + 1} / ${n}` : "";
  }

  // Index des gerade sichtbaren Blatts (im Vollbild)
  get blattNr() { return Math.round(this.seiten.scrollLeft / (this.seiten.clientWidth || 1)); }

  zuBlatt(nr, oben = true) {
    const blaetter = [...this.seiten.querySelectorAll(".noten-blatt")];
    if (!blaetter.length) return;
    nr = Math.max(0, Math.min(blaetter.length - 1, nr));
    const b = blaetter[nr];
    b.scrollTo({ top: oben ? 0 : b.scrollHeight });
    this.seiten.scrollTo({ left: nr * this.seiten.clientWidth, behavior: "smooth" });
  }

  blaettern(richtung) {
    const blaetter = [...this.seiten.querySelectorAll(".noten-blatt")];
    if (!blaetter.length) { if (this.optionen.amRand) this.optionen.amRand(richtung); return; }
    if (!this.istVollbild) {
      window.scrollBy({ top: richtung * window.innerHeight * 0.85, behavior: "smooth" });
      return;
    }
    const nr = this.blattNr, b = blaetter[nr];
    // Seite höher als der Bildschirm: zuerst innerhalb der Seite weiterscrollen
    if (richtung > 0 && b.scrollTop + b.clientHeight < b.scrollHeight - 5) {
      b.scrollBy({ top: b.clientHeight * 0.85, behavior: "smooth" });
    } else if (richtung < 0 && b.scrollTop > 5) {
      b.scrollBy({ top: -b.clientHeight * 0.85, behavior: "smooth" });
    } else if (this.optionen.amRand && (nr + richtung < 0 || nr + richtung >= blaetter.length)) {
      this.optionen.amRand(richtung);
    } else {
      this.zuBlatt(nr + richtung, richtung > 0);
    }
  }

  tippen(e) {
    if (!this.istVollbild || this.el.classList.contains("zeichnen")) return;
    const r = this.seiten.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width;
    if (x < 1 / 3) this.blaettern(-1);
    else if (x > 2 / 3) this.blaettern(1);
    else {
      clearTimeout(this.leisteTimer);
      this.el.classList.toggle("zeige-leiste");
    }
  }

  taste(e) {
    if (!this.istVollbild || e.target.closest("select, input, textarea") || this.el.hidden) return;
    if (["ArrowRight", "ArrowDown", "PageDown", " "].includes(e.key)) { e.preventDefault(); this.blaettern(1); }
    else if (["ArrowLeft", "ArrowUp", "PageUp"].includes(e.key)) { e.preventDefault(); this.blaettern(-1); }
    else if (e.key === "Escape") this.vollbild(false);
  }
}

// Bildschirm während des Auftritts nicht abschalten lassen (wo der Browser das kann)
export function wachHalten() {
  if (!("wakeLock" in navigator)) return;
  const holen = () => navigator.wakeLock.request("screen").catch(() => {});
  holen();
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") holen(); });
}

// Handschriftliche Notizen: Strich in Seitenkoordinaten (0…10000) auf eine Zeichenfläche malen
export function strichZeichnen(ctx, s, w, h) {
  const p = s.p;
  if (!p || p.length < 2) return;
  ctx.strokeStyle = s.f;
  ctx.lineWidth = Math.max(1, s.b / 1000 * w);
  ctx.lineCap = ctx.lineJoin = "round";
  ctx.beginPath();
  ctx.moveTo(p[0] / 10000 * w, p[1] / 10000 * h);
  if (p.length === 2) ctx.lineTo(p[0] / 10000 * w + .1, p[1] / 10000 * h);
  for (let i = 2; i < p.length; i += 2) ctx.lineTo(p[i] / 10000 * w, p[i + 1] / 10000 * h);
  ctx.stroke();
}
