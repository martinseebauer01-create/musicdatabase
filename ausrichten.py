"""Eingescannte Notenseiten richtig drehen und gerade rücken.

Für jede Seite, die aus einem eingescannten Bild besteht:
  1. Lage: Notenlinien laufen waagrecht → hochkant/quer richtig; laufen sie senkrecht → um 90° gedreht.
     Ob die Seite auf dem Kopf steht, verrät der Notenschlüssel samt Vorzeichen: er steht am Anfang
     jeder Notenzeile, also links (auf dem Kopf: rechts unten gespiegelt).
  2. Schräglage: der Winkel, bei dem die Notenlinien im Zeilenprofil am schärfsten sind.
Seiten ohne Notenlinien (Titelblatt, Text) und am Computer gesetzte PDFs bleiben unverändert.
Nur Pillow und pypdf, keine weiteren Pakete."""
import io
import math

MIN_WINKEL = 0.3         # kleiner: kaum sichtbar, neu komprimieren lohnt nicht
MAX_WINKEL = 8.0         # größer: eher keine Notenseite / Fehlmessung
MIN_SCAN = 800           # kleinere Bilder sind Logos o.ä.


def _tinte(bild, lang):
    """Graustufenbild verkleinert (längere Seite 'lang'), 255 = Tinte."""
    from PIL import Image
    g = bild.convert("L")
    f = lang / max(g.size)
    if f < 1:
        g = g.resize((max(1, round(g.size[0] * f)), max(1, round(g.size[1] * f))), Image.BOX)
    return g.point(lambda v: 255 if v < 160 else 0)


def _schaerfe(tinte, winkel):
    """Wie deutlich treten waagrechte Linien hervor, wenn man das Bild um 'winkel' Grad dreht."""
    from PIL import Image
    gedreht = tinte.rotate(winkel, resample=Image.BILINEAR, fillcolor=0) if winkel else tinte
    b, h = gedreht.size
    # nur die Mitte: Ecken, die beim Drehen leer werden, verfälschen sonst das Profil
    gedreht = gedreht.crop((b // 6, h // 12, b - b // 6, h - h // 12))
    werte = list(gedreht.resize((1, gedreht.size[1]), Image.BOX).getdata())
    mittel = sum(werte) / len(werte)
    return sum((v - mittel) ** 2 for v in werte) / len(werte)


def _bester_winkel(tinte, von, bis, schritt):
    beste, wert = 0.0, -1.0
    w = von
    while w <= bis + 1e-9:
        s = _schaerfe(tinte, w)
        if s > wert:
            beste, wert = w, s
        w += schritt
    return beste, wert


def lage_messen(bild):
    """Rückgabe (drehung, winkel, hinweis): drehung in {0, 90, 180, 270} (gegen den Uhrzeigersinn, wie
    PIL.Image.rotate), winkel = Feinkorrektur in Grad. (0, 0.0, …) = nichts zu tun."""
    from PIL import Image
    klein = _tinte(bild, 900)
    # 1. waagrecht oder senkrecht? (Notenlinien geben ein sehr scharfes Zeilenprofil)
    w0, s0 = _bester_winkel(klein, -MAX_WINKEL, MAX_WINKEL, 1.0)
    quer = klein.transpose(Image.ROTATE_90)
    w90, s90 = _bester_winkel(quer, -MAX_WINKEL, MAX_WINKEL, 1.0)
    drehung = 90 if s90 > 1.6 * s0 else 0
    if max(s0, s90) < 40:                                     # kaum Struktur: leere Seite o.ä.
        return 0, 0.0, "keine Notenlinien gefunden"
    # 2. Schräglage genauer (auf etwas größerem Bild)
    mittel = _tinte(bild, 1800)
    if drehung:
        mittel = mittel.transpose(Image.ROTATE_90)
    grob = w90 if drehung else w0
    fein, _ = _bester_winkel(mittel, grob - 1.0, grob + 1.0, 0.25)
    fein, _ = _bester_winkel(mittel, fein - 0.25, fein + 0.25, 0.05)
    winkel = round(fein, 2) if MIN_WINKEL <= abs(fein) <= MAX_WINKEL else 0.0
    # 3. auf dem Kopf? Notenschlüssel und Vorzeichen stehen links am Zeilenanfang
    gerade = bild.convert("L")
    if drehung:
        gerade = gerade.transpose(Image.ROTATE_90)
    if winkel:
        gerade = gerade.rotate(winkel, resample=Image.BILINEAR, fillcolor=255)
    stimmen = _kopf_stimmen(gerade)
    if stimmen is not None and stimmen < 0:
        drehung = (drehung + 180) % 360
    if stimmen is None:
        hinweis = "Notenzeilen zu unklar für die Kopf-Prüfung"
    else:
        hinweis = ""
    return drehung, winkel, hinweis


def _kopf_stimmen(gerade):
    """> 0: Schlüssel links (richtig), < 0: rechts (Seite steht auf dem Kopf), None: unklar."""
    import zeilen_abgleich as Z
    try:
        zeilen = Z.notenzeilen(gerade, mit_bild=True)
    except Exception:
        return None
    from PIL import Image
    stimmen, gezaehlt = 0, 0
    for z in zeilen:
        d, links, rechts = z["abstand"], z.get("links", 0), z.get("rechts", 0)
        if rechts - links < 20 * d or "bild" not in z:
            continue
        band = z["bild"].point(lambda v: 255 if v < 150 else 0)    # gerade gerückter Zeilenstreifen
        oben, unten = z["oben"], z["unten"]                          # Koordinaten im Streifen

        def dichte(xa, xb):
            # Schlüssel ragt über und unter das System hinaus, Vorzeichen füllen das System
            feld = band.crop((int(xa), int(max(0, oben - 1.2 * d)), int(xb), int(unten + 1.6 * d)))
            if feld.size[0] <= 0 or feld.size[1] <= 0:
                return 0.0
            return feld.resize((1, 1), Image.BOX).getpixel((0, 0)) / 255

        # Der Kasten der Zeile ist gerade ausgerichtet; links/rechts sind Spalten des Bildes
        li = dichte(links + 0.3 * d, links + 5 * d)
        re = dichte(rechts - 5 * d, rechts - 0.3 * d)
        if abs(li - re) < 0.03:
            continue
        gezaehlt += 1
        stimmen += 1 if li > re else -1
    if gezaehlt < 2 or abs(stimmen) < max(2, gezaehlt // 3):
        return None
    return stimmen


def _seitenbild(seite):
    """(bild, anteil) des größten eingebetteten Bildes; anteil = wie viel der Seite es bedeckt (grob)."""
    try:
        bilder = list(seite.images)
    except Exception:
        return None
    best = None
    for b in bilder:
        try:
            img = b.image
        except Exception:
            continue
        if best is None or img.size[0] * img.size[1] > best.size[0] * best.size[1]:
            best = img
    if best is None or min(best.size) < MIN_SCAN:
        return None
    return best


def _neue_seite(bild, breite_pt, hoehe_pt):
    """Einseitige PDF mit dem Bild, Seitengröße in Punkt."""
    from pypdf import PdfReader
    dpi = bild.size[0] / (breite_pt / 72)
    puffer = io.BytesIO()
    if bild.mode == "1":
        bild.save(puffer, "PDF", resolution=dpi)
    else:
        if bild.mode not in ("L", "RGB"):
            bild = bild.convert("RGB")
        bild.save(puffer, "PDF", resolution=dpi, quality=88)
    puffer.seek(0)
    seite = PdfReader(puffer).pages[0]
    return seite


def bild_ausrichten(bild, drehung, winkel):
    from PIL import Image
    if drehung:
        bild = bild.transpose({90: Image.ROTATE_90, 180: Image.ROTATE_180, 270: Image.ROTATE_270}[drehung])
    if winkel:
        modus = bild.mode
        arbeit = bild.convert("L") if modus in ("1", "P", "LA") else (bild.convert("RGB") if modus not in ("L", "RGB") else bild)
        weiss = 255 if arbeit.mode == "L" else (255, 255, 255)
        arbeit = arbeit.rotate(winkel, resample=Image.BICUBIC, fillcolor=weiss)
        bild = arbeit.point(lambda v: 0 if v < 128 else 255).convert("1") if modus == "1" else arbeit
    return bild


def pdf_ausrichten(quelle, ziel=None, seiten_drehung=None):
    """Richtet alle eingescannten Seiten aus. Schreibt nach 'ziel' (Standard: quelle überschreiben), aber nur
    wenn sich etwas ändert. seiten_drehung: {seitennr (0-basiert): (drehung, winkel)} statt selbst zu messen.
    Rückgabe: Liste je geänderter Seite {seite, drehung, winkel}."""
    from pypdf import PdfReader, PdfWriter
    leser = PdfReader(quelle)
    schreiber = PdfWriter()
    aenderungen = []
    for i, seite in enumerate(leser.pages):
        neu = None
        bild = _seitenbild(seite)
        # Gemessen wird am rohen Bild; ein /Rotate-Kennzeichen der Seite fällt beim Neuschreiben weg
        alt = int(seite.get("/Rotate", 0) or 0) % 360
        if bild is None and seiten_drehung and seiten_drehung.get(i, (0, 0))[0]:
            # am Computer gesetzte Seite: verlustfrei per Drehkennzeichen (pypdf dreht im Uhrzeigersinn)
            drehung = seiten_drehung[i][0]
            seite.rotate((360 - drehung) % 360)
            aenderungen.append({"seite": i + 1, "drehung": drehung, "winkel": 0.0})
        if bild is not None:
            if seiten_drehung is not None:
                drehung, winkel = seiten_drehung.get(i, (0, 0.0))
            else:
                drehung, winkel, _ = lage_messen(bild)
            if seiten_drehung is not None:
                drehung = (drehung - alt) % 360          # von Hand: bezogen auf die angezeigte Seite
            if drehung or winkel or alt:
                gesamt = drehung
                b, h = float(seite.mediabox.width), float(seite.mediabox.height)
                ausgerichtet = bild_ausrichten(bild, gesamt, winkel)
                # Seitengröße so, dass das Seitenverhältnis zum Bild passt
                ba, ha = ausrichten_groesse(b, h, ausgerichtet.size)
                neu = _neue_seite(ausgerichtet, ba, ha)
                # gemeldet wird die Drehung der angezeigten Seite (ein altes /Rotate drehte im Uhrzeigersinn)
                aenderungen.append({"seite": i + 1, "drehung": (gesamt + alt) % 360, "winkel": winkel})
        schreiber.add_page(neu if neu is not None else seite)
    if aenderungen:
        puffer = io.BytesIO()
        schreiber.write(puffer)
        with open(ziel or quelle, "wb") as f:
            f.write(puffer.getvalue())
    return aenderungen


def ausrichten_groesse(b, h, bildgroesse):
    """Seitengröße (Punkt) für das ausgerichtete Bild: kürzere Seite wie bisher die kürzere Seite."""
    kurz = min(b, h)
    bb, bh = bildgroesse
    if bb <= bh:
        return kurz, kurz * bh / bb
    return kurz * bb / bh, kurz


def beschreibung(aenderungen):
    if not aenderungen:
        return ""
    teile = []
    for a in aenderungen:
        t = []
        if a["drehung"]:
            t.append({90: "gedreht (lag quer)", 180: "umgedreht (stand auf dem Kopf)", 270: "gedreht (lag quer)"}
                     [a["drehung"]])
        if a["winkel"]:
            t.append(f"{abs(a['winkel']):.1f}° gerade gerückt".replace(".", ","))
        teile.append(f"S. {a['seite']} " + " und ".join(t))
    return "Scan ausgerichtet: " + "; ".join(teile) + "."
