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
import re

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
    # Wechsel von Zeile zu Zeile: dünne Linien ergeben viele, ein breiter Schatten (Buchfalz) nur zwei
    return sum((b - a) ** 2 for a, b in zip(werte, werte[1:])) / len(werte)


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
    if max(s0, s90) < 40:                                     # kaum Struktur: Titelblatt, Textseite, leer
        drehung = _schrift_lage_ganz(bild)
        return (drehung or 0), 0.0, ("Lage aus der Schrift bestimmt" if drehung is not None else "keine Notenlinien gefunden")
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
    #    … und steht die Schrift (Titel, Stimme, Komponist, Copyright) verkehrt? Die Schrift entscheidet,
    #    wenn sie eindeutig ist; sonst der Notenschlüssel.
    schrift = schrift_lage(gerade)
    stimmen = _kopf_stimmen(gerade) if schrift is None else None
    hinweis = ""
    if schrift is not None:
        kopfueber = schrift < 0
        hinweis = "Lage aus der Schrift bestimmt"
    elif stimmen is not None:
        kopfueber = stimmen < 0
        hinweis = "Lage aus den Notenschlüsseln bestimmt"
    else:
        ganz = schrift_lage(gerade, ganze_seite=True)      # z.B. Titelblatt: Schrift mitten auf der Seite
        kopfueber = ganz is not None and ganz < 0
        hinweis = "Lage aus der Schrift bestimmt" if ganz is not None else "auf-dem-Kopf-Prüfung unklar"
    if kopfueber:
        drehung = (drehung + 180) % 360
    return drehung, winkel, hinweis


# ---------------------------------------------------------------- Weiße Ränder

RAND_ABSTAND = 0.025      # so viel Weiß bleibt rund um die Noten (Anteil der kürzeren Seite)
RAND_MINDEST = 0.03       # erst abschneiden, wenn es sich lohnt (Anteil der Fläche)


def _inhalt_grenzen(profil, rand):
    """Erster und letzter Index mit Inhalt (mind. 3 Zeilen/Spalten am Stück); dunkle Scannerränder außen zählen nicht."""
    n = len(profil)
    werte = list(profil)
    aussen = max(1, int(n * 0.04))
    for i in list(range(aussen)) + list(range(n - aussen, n)):
        if werte[i] > 0.5:                     # Schatten/Kante des Scanners
            werte[i] = 0.0
    da = [v >= rand for v in werte]
    anfang = next((i for i in range(n - 2) if da[i] and da[i + 1] and da[i + 2]), None)
    ende = next((i for i in range(n - 1, 1, -1) if da[i] and da[i - 1] and da[i - 2]), None)
    return anfang, ende


def rand_kasten(bild):
    """Ausschnitt ohne überflüssigen weißen Rand (links, oben, rechts, unten) oder None, wenn es nicht lohnt."""
    from PIL import Image
    from PIL import ImageDraw
    tinte = _tinte(bild, 1000)
    b, h = tinte.size
    # dunkle Scannerkanten außen (fast ganz schwarze Spalten/Zeilen) ausblenden, sonst wirkt jede Zeile "beschrieben"
    zeichnen = ImageDraw.Draw(tinte)
    for _ in range(2):
        zeilen = [v / 255 for v in tinte.resize((1, h), Image.BOX).getdata()]
        spalten = [v / 255 for v in tinte.resize((b, 1), Image.BOX).getdata()]
        for x in list(range(int(b * 0.04))) + list(range(b - int(b * 0.04), b)):
            if spalten[x] > 0.5:
                zeichnen.line([(x, 0), (x, h)], fill=0)
        for y in list(range(int(h * 0.04))) + list(range(h - int(h * 0.04), h)):
            if zeilen[y] > 0.5:
                zeichnen.line([(0, y), (b, y)], fill=0)
    zeilen = [v / 255 for v in tinte.resize((1, h), Image.BOX).getdata()]
    spalten = [v / 255 for v in tinte.resize((b, 1), Image.BOX).getdata()]
    oben, unten = _inhalt_grenzen(zeilen, 0.004)
    links, rechts = _inhalt_grenzen(spalten, 0.004)
    if None in (oben, unten, links, rechts) or rechts - links < 0.3 * b or unten - oben < 0.3 * h:
        return None                            # (fast) leere Seite: nichts abschneiden
    f = bild.size[0] / b
    abstand = RAND_ABSTAND * min(bild.size)
    kasten = (max(0, round(links * f - abstand)), max(0, round(oben * f - abstand)),
              min(bild.size[0], round((rechts + 1) * f + abstand)), min(bild.size[1], round((unten + 1) * f + abstand)))
    flaeche = (kasten[2] - kasten[0]) * (kasten[3] - kasten[1])
    if flaeche > (1 - RAND_MINDEST) * bild.size[0] * bild.size[1]:
        return None
    return kasten


# ---------------------------------------------------------------- Doppelseiten

def _linien_zeilen(profil, schwelle=0.45):
    """Mitten der Notenlinien (Zeilen mit sehr viel Tinte) und dazwischenliegende Zwischenräume."""
    linien, start = [], None
    for y, v in enumerate(profil + [0]):
        if v >= schwelle and start is None:
            start = y
        elif v < schwelle and start is not None:
            linien.append((start + y - 1) // 2)
            start = None
    raeume = [(a + b) // 2 for a, b in zip(linien, linien[1:]) if 3 <= b - a <= 40]   # innerhalb eines Systems
    return linien, raeume


def doppelseite_mitte(gerade):
    """Bei zwei nebeneinander eingescannten Notenseiten: x-Position des Schnitts (Pixel), sonst None.

    Eine echte Querseite (z.B. Marschbuch) hat Notenlinien, die durch die Mitte laufen. Bei einer Doppelseite
    gibt es dort einen Streifen ohne Notenlinien – weißer Rand oder dunkler Buchfalz: In beiden Fällen sind die
    Zeilen der Linien dort nicht dunkler als die Zwischenräume."""
    from PIL import Image
    b0, h0 = gerade.size
    if b0 < 1.15 * h0:
        return None
    f = 1600 / b0
    tinte = gerade.convert("L").resize((1600, max(1, round(h0 * f))), Image.BOX).point(lambda v: 255 if v < 160 else 0)
    b, h = tinte.size
    seiten = []
    for xa, xb in ((0.08, 0.40), (0.60, 0.92)):
        streifen = tinte.crop((int(b * xa), 0, int(b * xb), h))
        profil = [v / 255 for v in streifen.resize((1, h), Image.BOX).getdata()]
        linien, raeume = _linien_zeilen(profil)
        seiten.append((linien, raeume) if len(linien) >= 10 and raeume else None)
    if not any(seiten):
        return None
    werte = []
    for x in range(int(b * 0.28), int(b * 0.72), 2):
        spalte = [v / 255 for v in tinte.crop((x, 0, x + 3, h)).resize((1, h), Image.BOX).getdata()]
        kontrast = 0.0
        for seite in seiten:
            if seite:
                linien, raeume = seite
                dunkel = sum(max(spalte[max(0, y - 1):y + 2]) for y in linien) / len(linien)
                hell = sum(spalte[y] for y in raeume) / len(raeume)
                kontrast = max(kontrast, dunkel - hell)
        werte.append((x, kontrast))
    # Streifen ohne Notenlinien (mind. 1 % der Breite), der Mitte am nächsten
    laeufe, start = [], None
    for x, k in werte + [(None, 1.0)]:
        if k < 0.25 and start is None:
            start = x
        elif k >= 0.25 and start is not None:
            laeufe.append((start, ende))
            start = None
        if k < 0.25:
            ende = x
    laeufe = [(a, e) for a, e in laeufe if e - a >= 0.01 * b]
    if not laeufe:
        return None
    mitte = b / 2
    a, e = min(laeufe, key=lambda l: 0 if l[0] <= mitte <= l[1] else min(abs(l[0] - mitte), abs(l[1] - mitte)))
    if all(seiten):
        x = (a + e) / 2
    else:                                   # nur eine Hälfte hat Noten: so nah wie möglich an der Mitte
        x = min(max(mitte, a), e)
    if not 0.3 * b <= x <= 0.7 * b:
        return None
    return round(x / f)


# ---------------------------------------------------------------- Schrift: steht sie richtig herum?

SCHRIFT_MIN = 10          # so viele sicher erkannte Buchstaben braucht eine Entscheidung
SCHRIFT_FAKTOR = 3        # … und so viel deutlicher muss eine Richtung sein


def _ocr():
    """pytesseract, wenn Tesseract installiert ist, sonst None."""
    try:
        import ocr
        if not ocr.verfuegbar():
            return None
        import pytesseract
        return pytesseract
    except Exception:
        return None


def _buchstaben(tess, bild):
    """Wie viele Buchstaben liest Tesseract mit hoher Sicherheit als echte Wörter?"""
    import ocr
    try:
        daten = tess.image_to_data(bild, lang=ocr._sprache, config="--psm 11", output_type=tess.Output.DICT)
    except Exception:
        return 0
    summe = 0
    for wort, sicher in zip(daten["text"], daten["conf"]):
        wort = (wort or "").strip()
        try:
            sicher = float(sicher)
        except (TypeError, ValueError):
            continue
        buchstaben = sum(ch.isalpha() for ch in wort)
        if sicher >= 70 and buchstaben >= 3 and buchstaben / len(wort) >= 0.75:
            summe += buchstaben
    return summe


def _schrift_streifen(gerade):
    """Kopf- und Fußbereich der Seite (dort steht die Schrift), verkleinert für schnelles Lesen."""
    from PIL import Image
    g = gerade.convert("L")
    if g.size[0] > 2000:
        f = 2000 / g.size[0]
        g = g.resize((2000, round(g.size[1] * f)), Image.LANCZOS)
    b, h = g.size
    return [g.crop((0, 0, b, int(h * 0.17))), g.crop((0, int(h * 0.83), b, h))]


def schrift_lage(gerade, ganze_seite=False):
    """+1: Schrift steht richtig, -1: steht auf dem Kopf, None: keine eindeutige Schrift / kein Tesseract.
    Gelesen werden Kopf- und Fußbereich (dort steht bei Noten die Schrift) oder die ganze Seite."""
    from PIL import Image
    tess = _ocr()
    if tess is None:
        return None
    if ganze_seite:
        g = gerade.convert("L")
        f = min(1.0, 2000 / max(g.size))
        streifen = [g.resize((round(g.size[0] * f), round(g.size[1] * f)), Image.LANCZOS) if f < 1 else g]
    else:
        streifen = _schrift_streifen(gerade)
    auf = sum(_buchstaben(tess, s) for s in streifen)
    kopf = sum(_buchstaben(tess, s.transpose(Image.ROTATE_180)) for s in streifen)
    if auf >= SCHRIFT_MIN and auf >= SCHRIFT_FAKTOR * kopf:
        return 1
    if kopf >= SCHRIFT_MIN and kopf >= SCHRIFT_FAKTOR * auf:
        return -1
    return None


def _schrift_lage_ganz(bild):
    """Seite ohne Notenlinien (Titelblatt, Text): Drehung (0/90/180/270, gegen den Uhrzeigersinn) aus der
    Schrift, oder None. Erst Tesseracts eigene Lageerkennung, sonst alle vier Richtungen probelesen."""
    from PIL import Image
    tess = _ocr()
    if tess is None:
        return None
    g = bild.convert("L")
    if max(g.size) > 2000:
        f = 2000 / max(g.size)
        g = g.resize((round(g.size[0] * f), round(g.size[1] * f)), Image.LANCZOS)
    try:
        osd = tess.image_to_osd(g, config="--psm 0")
        dreh = int(re.search(r"Rotate:\s*(\d+)", osd).group(1))
        sicher = float(re.search(r"Orientation confidence:\s*([\d.]+)", osd).group(1))
        if sicher >= 2:
            return (360 - dreh) % 360                     # Tesseract: im Uhrzeigersinn
    except Exception:
        pass
    punkte = {}
    for d in (0, 90, 180, 270):
        probe = g.transpose({90: Image.ROTATE_90, 180: Image.ROTATE_180, 270: Image.ROTATE_270}[d]) if d else g
        punkte[d] = _buchstaben(tess, probe)
    beste = max(punkte, key=punkte.get)
    zweite = max(v for d, v in punkte.items() if d != beste)
    if punkte[beste] >= SCHRIFT_MIN and punkte[beste] >= SCHRIFT_FAKTOR * zweite:
        return beste
    return None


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


def pdf_ausrichten(quelle, ziel=None, seiten_drehung=None, teilen=True, raender=True):
    """Richtet alle eingescannten Seiten aus und teilt Doppelseiten. Schreibt nach 'ziel' (Standard: quelle
    überschreiben), aber nur wenn sich etwas ändert. seiten_drehung: {seitennr (0-basiert): (drehung, winkel)}
    statt selbst zu messen (dann wird nicht geteilt).
    Rückgabe: Liste je geänderter Seite {seite, drehung, winkel, neu: [neue Seitennummern]}."""
    from pypdf import PdfReader, PdfWriter
    leser = PdfReader(quelle)
    schreiber = PdfWriter()
    aenderungen = []
    for i, seite in enumerate(leser.pages):
        neue = []
        beschnitten = False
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
                drehung = (drehung - alt) % 360          # von Hand: bezogen auf die angezeigte Seite
            else:
                drehung, winkel, _ = lage_messen(bild)
            # Auflösung des Scans: daraus die Seitengröße jedes neuen Bildes
            b, h = float(seite.mediabox.width), float(seite.mediabox.height)
            dpi = max(bild.size) / (max(b, h) / 72) if max(b, h) else 300
            ausgerichtet = bild_ausrichten(bild, drehung, winkel) if (drehung or winkel or alt) else bild
            mitte = doppelseite_mitte(ausgerichtet.convert("L")) if teilen and seiten_drehung is None else None
            if mitte:
                haelften = [ausgerichtet.crop((0, 0, mitte, ausgerichtet.size[1])),
                            ausgerichtet.crop((mitte, 0, ausgerichtet.size[0], ausgerichtet.size[1]))]
                for teil in haelften:              # jede Hälfte für sich gerade rücken
                    d2, w2, _ = lage_messen(teil)
                    if d2 in (0, 180) and (d2 or w2):
                        teil = bild_ausrichten(teil, d2, w2)
                    kasten = rand_kasten(teil) if raender else None
                    if kasten:
                        teil = teil.crop(kasten)
                    neue.append(_neue_seite(teil, teil.size[0] / dpi * 72, teil.size[1] / dpi * 72))
            else:
                kasten = rand_kasten(ausgerichtet) if raender and seiten_drehung is None else None
                if kasten:
                    ausgerichtet = ausgerichtet.crop(kasten)
                if drehung or winkel or alt or kasten:
                    neue.append(_neue_seite(ausgerichtet, ausgerichtet.size[0] / dpi * 72, ausgerichtet.size[1] / dpi * 72))
                    beschnitten = bool(kasten)
            if neue:
                # gemeldet wird die Drehung der angezeigten Seite (ein altes /Rotate drehte im Uhrzeigersinn)
                aenderungen.append({"seite": i + 1, "drehung": (drehung + alt) % 360, "winkel": winkel,
                                    "geteilt": len(neue) > 1, "beschnitten": beschnitten or len(neue) > 1})
        start = len(schreiber.pages) + 1
        for n in (neue or [seite]):
            schreiber.add_page(n)
        if neue and aenderungen and aenderungen[-1]["seite"] == i + 1:
            aenderungen[-1]["neu"] = list(range(start, start + len(neue)))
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
        if a.get("geteilt"):
            t.append("Doppelseite in zwei Seiten geteilt")
        elif a.get("beschnitten"):
            t.append("weißer Rand abgeschnitten")
        teile.append(f"S. {a['seite']} " + (", ".join(t[:-1]) + " und " + t[-1] if len(t) > 1 else "".join(t)))
    return "Scan ausgerichtet: " + "; ".join(teile) + "."
