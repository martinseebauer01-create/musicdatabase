// Notenansicht für Tablets: zeichnet PDFs mit PDF.js selbst (eingebettete PDFs zeigen viele
// Tablet-Browser nicht an) und bietet einen Vollbildmodus, in dem man nur die Noten sieht.
// Im Vollbild: rechts tippen / Pfeil rechts / Bild-ab = weiterblättern, links = zurück,
// Mitte = Leiste ein-/ausblenden. Funktioniert auch mit Bluetooth-Blätterpedalen.

const PDFJS = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/";
let pdfjs = null;

async function ladePdfjs() {
  if (!pdfjs) {
    pdfjs = await import(PDFJS + "pdf.min.mjs");
    pdfjs.GlobalWorkerOptions.workerSrc = PDFJS + "pdf.worker.min.mjs";
  }
  return pdfjs;
}

export class Notenansicht {
  constructor(el) {
    this.el = el;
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
    document.addEventListener("keydown", e => this.taste(e));
    const geaendert = () => {
      const an = document.fullscreenElement || document.webkitFullscreenElement;
      if (!an && this.api) this.vollbild(false);
    };
    document.addEventListener("fullscreenchange", geaendert);
    document.addEventListener("webkitfullscreenchange", geaendert);
  }

  get istVollbild() { return this.el.classList.contains("vollbild"); }

  async zeige(url, erzwingen = false) {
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
      const doc = await lib.getDocument({ url }).promise;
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
        this.seiten.append(c);
      }
      this.seiten.scrollTo(0, 0);
    } catch (e) {
      if (lauf !== this.lauf) return;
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
      this.seiten.scrollTo(0, 0);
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

  blaettern(richtung) {
    const s = this.seiten;
    const seiten = [...s.querySelectorAll(".noten-seite")];
    if (!seiten.length) return;
    if (this.istVollbild) {
      const x = s.scrollLeft;
      const ziel = richtung > 0 ? seiten.find(p => p.offsetLeft > x + 5)
                                : seiten.filter(p => p.offsetLeft < x - 5).pop();
      s.scrollTo({ left: ziel ? ziel.offsetLeft : (richtung > 0 ? s.scrollWidth : 0), behavior: "smooth" });
    } else {
      window.scrollBy({ top: richtung * window.innerHeight * 0.85, behavior: "smooth" });
    }
  }

  tippen(e) {
    if (!this.istVollbild) return;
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
    if (!this.istVollbild || e.target.closest("select, input, textarea")) return;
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
