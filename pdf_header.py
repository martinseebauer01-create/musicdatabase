"""Liest aus dem Kopf (Header) einer Noten-PDF Titel, Stimme, Komponist und Arrangeur.

Vorgehen:
1. Text der ersten Seite mit Position und Schriftgröße auslesen (funktioniert bei PDFs
   aus Notensatzprogrammen wie MuseScore, Sibelius, Finale, Dorico, Capella).
2. Nur den oberen Bereich der Seite (Header) betrachten und heuristisch zuordnen:
   - Stimme: Zeile, die wie eine Instrumentenbezeichnung aussieht ("1. Trompete in B")
   - Komponist / Arrangeur: beschriftete Zeilen ("Musik:", "Arr.:") oder rechtsbündiger Text
   - Titel: größte Schrift im Header
3. Was nicht gefunden wird, wird aus dem Dateinamen ergänzt ("Titel - 1. Trompete.pdf").

Gescannte PDFs (nur Bild, kein Text) liefern keinen Text; dann bleibt nur der Dateiname
und der Archivar trägt die Daten beim Prüfen von Hand ein.
"""
import os
import re
import unicodedata

from pypdf import PdfReader

# --------------------------------------------------------------------------- Stimmen

_INSTRUMENTE = [
    r"(?:Es|B|Bass|Alt)[- ]?Klarinette", r"Klarinette", r"Clarinet(?:te)?", r"Piccolo",
    r"(?:Quer)?fl[öo]te", r"Flute", r"Oboe", r"Englischhorn", r"Fagott", r"Bassoon",
    r"(?:Sopran|Alt|Tenor|Bariton|Baritone|Alto)[- ]?Sax(?:ophon(?:e)?|\.)?", r"Saxophon(?:e)?",
    r"Fl(?:ü|ue|u|ii|i)gelhorn", r"Trompete", r"Trumpet", r"Kornett", r"Cornet",
    r"Tenorhorn", r"Bariton(?:e|horn)?", r"Euphonium", r"Waldhorn", r"Horn", r"H[öo]rner",
    r"Bassposaune", r"Posaune", r"(?:Bass )?Trombone", r"Tuba", r"Tuben",
    r"Kontrabass", r"E-Bass", r"Bass",
    r"Schlagzeug", r"Schlagwerk", r"Kleine Trommel", r"Gro(?:ß|ss)e Trommel", r"Becken",
    r"Pauken?", r"Timpani", r"Percussion", r"Drum ?Set", r"Drums", r"Glockenspiel", r"Lyra",
    r"Xylophon", r"Vibraphon", r"Mallets",
    r"Direktion", r"Partitur", r"Dirigierstimme", r"Score", r"Conductor",
    r"Klavier", r"Piano", r"Keyboard", r"Gitarre", r"Guitar", r"Gesang", r"Vocals?",
    r"Violine", r"Violoncello", r"Viola", r"Cello", r"Harfe",
]
_NUM = r"(?:[1-4]|I{1,3}|IV)"
_PRE = (
    r"(?P<pre>"
    r"[1-4]\.?\s*(?:[/+&,]|und)\s*[1-4]\.\s*"   # 1./2. Trompete, 1. und 2. Trompete
    r"|" + _NUM + r"\s*\.\s*"                     # 1. Trompete, II. Posaune
    r"|[1-4]\s+"                                  # 1 Trompete
    r"|(?i:1st|2nd|3rd|4th|erste|zweite|dritte|vierte)\s+"
    r")?"
)
_TON = r"(?:\s*\(?\s*(?:(?i:in)\s+)?(?P<{n}>Bb|B♭|Eb|E♭|Ab|Es|ES|As|AS|B|F|C|D|G|E)\s*\)?(?![\wäöü]))?"
_POST = r"(?:\s*(?P<post>[1-4](?:\s*[+/&]\s*[1-4])?|I{1,3}|IV)(?![\wäöü.]))?"
_EIN_INSTR = r"(?i:" + "|".join(_INSTRUMENTE) + r")(?![a-zäöüß])"
_INSTR = r"(?P<instr>" + _EIN_INSTR + r"(?:\s*/\s*" + _EIN_INSTR + r")?)"     # auch "Bariton/Euphonium"

_ZUSATZ = r"(?:\s*\((?P<zusatz>[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß .-]{1,24})\))?"   # z.B. "(Melodie)"

STIMME_RE = re.compile(
    r"(?<![A-Za-zÄÖÜäöüß])" + _PRE + _INSTR + _TON.format(n="ton1") + _POST + _TON.format(n="ton2") + _ZUSATZ
)

_ROEMISCH = {"I": "1", "II": "2", "III": "3", "IV": "4"}
_WORT = {"1st": "1", "2nd": "2", "3rd": "3", "4th": "4", "erste": "1", "zweite": "2", "dritte": "3", "vierte": "4"}
_TONART = {"Bb": "B", "B♭": "B", "Eb": "Es", "E♭": "Es", "Ab": "As", "E": "Es", "ES": "Es", "AS": "As"}   # "Alt-Sax 1 E" = in Es
_SAX = {"sopran": "Sopransaxophon", "alt": "Altsaxophon", "alto": "Altsaxophon", "tenor": "Tenorsaxophon",
        "bariton": "Baritonsaxophon", "baritone": "Baritonsaxophon"}


def _instrument_name(roh):
    """Einheitliche Schreibweise: 'Flugelhorn' -> 'Flügelhorn', 'Alt-Sax.' / 'Alto Sax' -> 'Altsaxophon'."""
    if "/" in roh:
        return "/".join(_instrument_name(t) for t in roh.split("/"))
    instr = re.sub(r"(?i)fl(?:ü|ue|u|ii|i)gelhorn", "Flügelhorn", roh.strip())
    if instr.isupper() and len(instr) > 3:          # "BARITON" -> "Bariton"
        instr = instr.capitalize()
    sax = re.fullmatch(r"(?i)(sopran|alto|alt|tenor|baritone|bariton)[- ]?sax(?:ophon(?:e)?)?\.?", instr)
    if sax:
        return _SAX[sax.group(1).lower()]
    return instr[0].upper() + instr[1:]


def _ordnungszahl(roh):
    """'1.' / 'II' / '2nd' / '1+2' / '1./2.' -> '1.' / '2.' / '2.' / '1./2.'"""
    if not roh:
        return ""
    roh = roh.strip().rstrip(".").strip()
    teile = re.split(r"\s*(?:[/+&,]|und)\s*", roh)
    zahlen = []
    for t in teile:
        t = t.strip().rstrip(".")
        t = _ROEMISCH.get(t, _WORT.get(t.lower(), t))
        if t:
            zahlen.append(t + ".")
    return "/".join(zahlen)


def _stimme_aus_match(m):
    instr = _instrument_name(m.group("instr"))
    ordz = _ordnungszahl(m.group("pre")) or _ordnungszahl(m.group("post"))
    ton = m.group("ton1") or m.group("ton2")
    ton = _TONART.get(ton, ton) if ton else ""
    zusatz = m.group("zusatz")
    text = (ordz + " " if ordz else "") + instr + (" in " + ton if ton else "") + (f" ({zusatz.strip()})" if zusatz else "")
    return re.sub(r"\s+", " ", text).strip()


_JUNIOR = re.compile(r"(?i)(?<![a-zäöüß])junior(?:[- ]?(?:stimme|part))?(?![a-zäöüß])")
_OHNE_INSTRUMENT = re.compile(
    r"\s*(?:(?P<pre>[1-4])\s*\.?\s*)?(?:(?:in\s+)?(?P<ton>Bb|B♭|Eb|E♭|Ab|Es|As|B|F|C|D|G|E))?\s*(?:(?P<post>[1-4])\s*)?")


def finde_stimme(text):
    """Liefert (stimme, anteil) – anteil = wie viel der Zeile die Stimmenangabe ausmacht.
    Junior-Stimmen (für Anfänger) sind eigene Stimmen, einheitlich geschrieben:
    'Junior Trompete in B', 'Trompete in B (Junior)' -> 'Junior-Trompete in B',
    ohne Instrument 'Junior 1 in B' -> 'Junior 1 in B'."""
    treffer = _finde_stimme(text)
    j = _JUNIOR.search(text or "")
    if not j:
        return treffer
    rest = re.sub(r"\s*[-–]\s*$", " ", text[:j.start()]) + " " + re.sub(r"^\s*[-–]\s*", " ", text[j.end():])
    rest = re.sub(r"\(\s*,\s*|,\s*\)", lambda m: "(" if "(" in m.group(0) else ")", rest)   # "(Melodie, )" -> "(Melodie)"
    rest = re.sub(r"\s+", " ", re.sub(r"\(\s*\)", "", rest)).strip(" -–:")
    laenge = max(len(text.strip()), 1)
    innen = _finde_stimme(rest) if rest else None
    if innen:
        name = innen[0]
        m = STIMME_RE.search(name)
        name = name[:m.start("instr")] + "Junior-" + name[m.start("instr"):]   # "1. Junior-Trompete in B"
        return name, min(1.0, (innen[1] * len(rest) + len(j.group(0))) / laenge)
    m = _OHNE_INSTRUMENT.fullmatch(rest)
    if m and rest:                          # Junior-Stimme ohne Instrument ("Junior 1 in B"); "Junior" allein zählt nicht
        ton = m.group("ton")
        name = "Junior" + (f" {m.group('pre') or m.group('post')}" if (m.group("pre") or m.group("post")) else "") \
               + (f" in {_TONART.get(ton, ton)}" if ton else "")
        return name, min(1.0, (len(j.group(0)) + len(rest)) / laenge)
    return treffer


def _finde_stimme(text):
    best = None
    for m in STIMME_RE.finditer(text):
        anteil = len(m.group(0).strip()) / max(len(text.strip()), 1)
        if best is None or anteil > best[1]:
            best = (_stimme_aus_match(m), anteil)
    return best


def normalisiere_stimme(text):
    """Bringt eine von Hand eingegebene Stimme in die Standardform (falls erkennbar)."""
    text = re.sub(r"\s+", " ", (text or "")).strip()
    treffer = finde_stimme(text)
    if treffer and treffer[1] > 0.6:
        return treffer[0]
    return text


def stimme_schluessel(text):
    """Vergleichsschlüssel einer Stimme. Tonart und Zusatz gehören dazu:
    '1. Posaune in C' und '1. Posaune in B' sind verschiedene Stimmen."""
    t = normalisiere_stimme(text).casefold().replace("ß", "ss")
    return re.sub(r"[\s.]+", " ", t).strip()


# --------------------------------------------------------------------------- Instrumente & Reihenfolge

# Instrumentenfamilien in fester Partiturordnung (Blasorchester). Die Reihenfolge der Liste
# ist die Sortierreihenfolge der Stimmen; das Muster muss die ganze Instrumentenbezeichnung treffen.
FAMILIEN = [
    ("Direktion", r"direktion|partitur|dirigierstimme|score|conductor"),
    ("Piccolo", r"piccolo"),
    ("Flöte", r"(?:quer)?fl[öo]te|flute"),
    ("Oboe", r"oboe|englischhorn"),
    ("Fagott", r"fagott|bassoon"),
    ("Es-Klarinette", r"es[- ]?klarinette"),
    ("Klarinette", r"(?:b[- ]?|alt[- ]?)?klarinette|clarinet(?:te)?"),
    ("Bassklarinette", r"bass[- ]?klarinette"),
    ("Sopransaxophon", r"sopran[- ]?sax(?:ophon(?:e)?)?"),
    ("Altsaxophon", r"alt(?:o)?[- ]?sax(?:ophon(?:e)?)?"),
    ("Tenorsaxophon", r"tenor[- ]?sax(?:ophon(?:e)?)?"),
    ("Baritonsaxophon", r"bariton(?:e)?[- ]?sax(?:ophon(?:e)?)?"),
    ("Saxophon", r"saxophon(?:e)?"),
    ("Flügelhorn", r"flügelhorn"),
    ("Kornett", r"kornett|cornet"),
    ("Trompete", r"trompete|trumpet"),
    ("Horn", r"waldhorn|horn|h[öo]rner"),
    ("Tenorhorn", r"tenorhorn"),
    ("Bariton", r"bariton(?:e|horn)?|euphonium"),
    ("Posaune", r"posaune|trombone"),
    ("Bassposaune", r"bass[- ]?posaune|bass trombone"),
    ("Tuba", r"tuba|tuben|bass"),
    ("Kontrabass", r"kontrabass|e-bass"),
    ("Pauken", r"pauken?|timpani"),
    ("Schlagwerk", r"schlagzeug|schlagwerk|kleine trommel|gro(?:ß|ss)e trommel|becken|percussion|drum ?set|drums"),
    ("Mallets", r"glockenspiel|lyra|xylophon|vibraphon|mallets"),
    ("Klavier", r"klavier|piano|keyboard"),
    ("Gitarre", r"gitarre|guitar"),
    ("Harfe", r"harfe"),
    ("Gesang", r"gesang|vocals?"),
    ("Violine", r"violine"),
    ("Viola", r"viola"),
    ("Cello", r"violoncello|cello"),
]
FAMILIEN_NAMEN = [n for n, _ in FAMILIEN]
_FAMILIEN_RE = [(i, n, re.compile(muster, re.I)) for i, (n, muster) in enumerate(FAMILIEN)]


def instrument_familie(stimme):
    """'2. Posaune in C' -> 'Posaune', '1. Alt-Saxophon in Es' -> 'Altsaxophon', sonst ''."""
    m = STIMME_RE.search(stimme or "")
    if not m:
        return ""
    instr = re.sub(r"(?i)fl(?:ü|ue|u|ii|i)gelhorn", "flügelhorn", m.group("instr").split("/")[0].strip()).rstrip(".")
    for _, name, muster in _FAMILIEN_RE:
        if muster.fullmatch(instr):
            return name
    return ""


def _stimme_merkmale(stimme):
    """'1. Klarinette in B (Melodie)' -> ('Klarinette', '1.', 'B', 'melodie'); leere Teile = nicht angegeben."""
    text = normalisiere_stimme(stimme)
    junior = bool(_JUNIOR.search(text))
    if junior:                                              # "1. Junior-Trompete in B" -> wie "1. Trompete in B"
        j = _JUNIOR.search(text)
        text = text[:j.start()] + text[j.end():].lstrip("-– ")
    m = STIMME_RE.search(text)
    if not m:
        return None
    ton = m.group("ton1") or m.group("ton2") or ""
    return (instrument_familie(stimme), _ordnungszahl(m.group("pre")) or _ordnungszahl(m.group("post")),
            _TONART.get(ton, ton), ((m.group("zusatz") or "").strip().casefold() + (" junior" if junior else "")).strip())


def gleiche_stimme(a, b):
    """True, wenn a und b dieselbe Stimme meinen können – auch wenn Nummer oder Tonart fehlt
    ('1. Klarinette in B' / '1. Klarinette' / 'Klarinette in B'), aber nicht bei Widerspruch
    ('1. Posaune in C' / '1. Posaune in B', '1. Klarinette' / '2. Klarinette') und nicht bei
    anderem Zusatz ('1. Horn in F' / '1. Horn in F (Melodie)')."""
    if stimme_schluessel(a) == stimme_schluessel(b):
        return True
    ma, mb = _stimme_merkmale(a), _stimme_merkmale(b)
    if not ma or not mb or not ma[0] or ma[0] != mb[0]:
        return False
    if ma[3] != mb[3]:            # Zusatz wie "(Melodie)" kennzeichnet eine eigene Stimme
        return False
    return all(not x or not y or x == y for x, y in zip(ma[1:3], mb[1:3]))


def stimmen_sortierschluessel(stimme):
    """Sortierung: Partiturordnung der Instrumente, dann 1., 2., 3. …, dann Tonart/Zusatz."""
    familie = instrument_familie(stimme)
    rang = FAMILIEN_NAMEN.index(familie) if familie else len(FAMILIEN_NAMEN)
    zahl = re.match(r"\s*(\d+)", stimme or "")
    return (0 if stimme else 1, rang, int(zahl.group(1)) if zahl else 0, (stimme or "").casefold())


def titel_schluessel(text):
    t = unicodedata.normalize("NFKC", text or "").casefold().replace("ß", "ss")
    t = re.sub(r"[^\w]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


# --------------------------------------------------------------------------- Text auslesen

def _saeubern(text):
    text = unicodedata.normalize("NFC", text or "")
    # Notensymbole liegen meist in der Private-Use-Area -> entfernen
    text = "".join(
        " " if ch in "\r\n\t" else ch
        for ch in text
        if not ("\ue000" <= ch <= "\uf8ff") and (unicodedata.category(ch)[0] != "C" or ch in "\r\n\t")
    )
    return re.sub(r"\s+", " ", text).strip()


def _buchstaben(text):
    return sum(ch.isalpha() for ch in text)


def _fragmente(page):
    frags = []

    def visitor(text, cm, tm, font_dict, font_size):
        t = _saeubern(text)
        if not t:
            return
        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        skala = ((tm[2] ** 2 + tm[3] ** 2) ** 0.5) * ((cm[2] ** 2 + cm[3] ** 2) ** 0.5)
        groesse = float(font_size or 0) * (skala or 1)
        frags.append({"t": t, "x": float(x), "y": float(y), "s": abs(groesse)})

    try:
        page.extract_text(visitor_text=visitor)
    except Exception:
        return []
    return frags


def _zeilen(frags):
    zeilen = []
    for f in sorted(frags, key=lambda f: (-f["y"], f["x"])):
        tol = max(2.0, 0.35 * (f["s"] or 8))
        for z in zeilen:
            if abs(z["y"] - f["y"]) <= tol:
                z["frags"].append(f)
                break
        else:
            zeilen.append({"y": f["y"], "frags": [f]})
    ergebnis = []
    for z in zeilen:
        fr = sorted(z["frags"], key=lambda f: f["x"])
        # Fragmente mit großem Abstand sind eigene Textblöcke (z.B. Stimme links, Komponist rechts)
        bloecke = [[fr[0]]]
        for f in fr[1:]:
            vorher = bloecke[-1][-1]
            ende = vorher["x"] + len(vorher["t"]) * (vorher["s"] or 8) * 0.55
            if f["x"] - ende > 3 * max(vorher["s"] or 8, 8):
                bloecke.append([f])
            else:
                bloecke[-1].append(f)
        for b in bloecke:
            text = ""
            for i, f in enumerate(b):
                if i and not text.endswith(" ") and not f["t"].startswith(" "):
                    vorher = b[i - 1]
                    ende = vorher["x"] + len(vorher["t"]) * (vorher["s"] or 8) * 0.45
                    text += " " if f["x"] - ende > 0.15 * (f["s"] or 8) else ""
                text += f["t"]
            text = re.sub(r"\s+", " ", text).strip()
            if _buchstaben(text) < 2:
                continue
            x0 = b[0]["x"]
            x1 = b[-1]["x"] + len(b[-1]["t"]) * (b[-1]["s"] or 8) * 0.5
            ergebnis.append({"text": text, "y": z["y"], "x0": x0, "x1": x1,
                             "s": max(f["s"] for f in b)})
    return ergebnis


# --------------------------------------------------------------------------- Zuordnung

_ARR_LABEL = re.compile(
    r"^\(?\s*(?:arr(?:\.|angement|angiert|anged|angiert von)?|bearb(?:\.|eitung|eitet)?|satz|"
    r"instrumentation|instr\.|orch(?:\.|estration)?|transcription|transkription)"
    r"\s*(?:by|von|:)?\s*:?\s*(?P<name>.+?)\)?$", re.I)
_KOMP_LABEL = re.compile(
    r"^(?:(?:worte|text)\s*(?:und|&)\s*)?(?:musik|music|melodie|weise|komposition|komponist|"
    r"komp\.|comp\.|composer|composed)\s*(?:by|von|:)?\s*:?\s*(?P<name>.+)$", re.I)
_KOMP_ARR = re.compile(
    r"^(?P<komp>.+?)\s*[,/;–-]?\s*\(?\s*(?:arr\.?|arrangement:?|arrangiert von|arranged by|bearb\.?|satz:?)"
    r"\s*(?:von|by)?\s*:?\s*(?P<arr>[^)]+)\)?$", re.I)
_BY = re.compile(r"^(?:by|von)\s+(?P<name>.+)$", re.I)
_RAUSCHEN = re.compile(
    r"(?i)^(?:copyright|©|\(c\)|alle rechte|all rights|www\.|http|seite|page|verlag|edition|"
    r"tempo|allegro|andante|moderato|marschtempo|marcia|maestoso|adagio|largo|presto|vivace|"
    r"langsam|gemütlich|frisch)|^\s*[♩=\d\s.,]+$")


def _name(text):
    return text.strip(" :,-–()")


def _aus_header(zeilen, breite):
    info = {"titel": "", "stimme": "", "komponist": "", "arrangeur": ""}
    benutzt = set()

    # Stimme: Zeile mit Instrumentenbezeichnung, die möglichst die ganze Zeile ausmacht
    beste = None
    for i, z in enumerate(zeilen):
        t = finde_stimme(z["text"])
        if t and t[1] >= 0.4 and (beste is None or t[1] > beste[1][1]):
            beste = (i, t)
    if beste:
        info["stimme"] = beste[1][0]
        benutzt.add(beste[0])

    # Beschriftete Zeilen
    for i, z in enumerate(zeilen):
        if i in benutzt:
            continue
        t = z["text"]
        m = _KOMP_LABEL.match(t)
        if m:
            name = m.group("name")
            m2 = _KOMP_ARR.match(name)
            if m2:
                info["komponist"] = info["komponist"] or _name(m2.group("komp"))
                info["arrangeur"] = info["arrangeur"] or _name(m2.group("arr"))
            else:
                info["komponist"] = info["komponist"] or _name(name)
            benutzt.add(i)
            continue
        m = _ARR_LABEL.match(t)
        if m and len(t) < 80:
            info["arrangeur"] = info["arrangeur"] or _name(m.group("name"))
            benutzt.add(i)
            continue
        m = _KOMP_ARR.match(t)
        if m and z["x0"] > breite * 0.4:
            info["komponist"] = info["komponist"] or _name(m.group("komp"))
            info["arrangeur"] = info["arrangeur"] or _name(m.group("arr"))
            benutzt.add(i)

    # Titel: größte Schrift (bei Gleichstand: weiter oben)
    kandidaten = [(i, z) for i, z in enumerate(zeilen)
                  if i not in benutzt and _buchstaben(z["text"]) >= 3 and not _RAUSCHEN.search(z["text"])]
    if kandidaten:
        i, z = max(kandidaten, key=lambda iz: (round(iz[1]["s"], 1), iz[1]["y"]))
        info["titel"] = z["text"]
        benutzt.add(i)
        titel_groesse = z["s"]
    else:
        titel_groesse = 0

    # Komponist ohne Beschriftung: rechtsbündiger Text, kleiner als der Titel
    if not info["komponist"]:
        for i, z in enumerate(zeilen):
            if i in benutzt or _RAUSCHEN.search(z["text"]):
                continue
            mitte = (z["x0"] + z["x1"]) / 2
            if mitte > breite * 0.6 and z["x0"] > breite * 0.4 and (not titel_groesse or z["s"] <= titel_groesse):
                m = _BY.match(z["text"])
                info["komponist"] = _name(m.group("name") if m else z["text"])
                benutzt.add(i)
                break
    return info


def _aus_dateiname(dateiname):
    stamm = os.path.splitext(os.path.basename(dateiname or ""))[0]
    stamm = re.sub(r"[_]+", " ", stamm)
    info = {"titel": "", "stimme": ""}
    m = None
    for kand in STIMME_RE.finditer(stamm):
        m = kand  # letzte Instrumentenangabe im Namen ist meist die Stimme
    if m:
        info["stimme"] = _stimme_aus_match(m)
        stamm = (stamm[:m.start()] + " " + stamm[m.end():])
    stamm = re.sub(r"^\s*\d{1,4}\s*[-.)]?\s+", "", stamm)          # führende Archivnummer
    info["titel"] = re.sub(r"\s+", " ", stamm).strip(" -–_.,()")
    return info


def _seite_lesen(seite, ocr_erlaubt=True):
    """Zeilen einer Seite mit Position/Schriftgröße. Bei gescannten Seiten (kein Text)
    wird – falls verfügbar – der Kopfbereich per Texterkennung gelesen.
    Gibt (zeilen, breite, hoehe, unten, art) zurück; art = 'pdf', 'ocr' oder ''."""
    box = seite.mediabox
    zeilen = _zeilen(_fragmente(seite))
    if zeilen:
        return zeilen, float(box.width), float(box.height), float(box.bottom), "pdf"
    if ocr_erlaubt:
        try:
            import ocr
            erg = ocr.ocr_zeilen(seite)
        except Exception:
            erg = None
        if erg and erg[0]:
            return (*erg, "ocr")
    return [], float(box.width), float(box.height), float(box.bottom), ""


def _header_info(zeilen, breite, hoehe, unten):
    header = [z for z in zeilen if z["y"] >= unten + hoehe * 0.62] or zeilen[:12]
    info = _aus_header(header, breite)
    info["rohtext"] = "\n".join(z["text"] for z in header)[:2000]
    return info


_PARTITUR = re.compile(r"(?i)partitur|direktion|dirigier|score|conductor")


def _stimmen_beginn(zeilen, hoehe, unten):
    """Liefert die Stimme, wenn auf dieser Seite eine neue Stimme beginnt, sonst ''.

    Eine neue Stimme erkennt man an einer Instrumentenbezeichnung oben auf der Seite.
    Seiten mit vielen verschiedenen Instrumentennamen sind Partiturseiten (Beschriftung
    der Notensysteme) und zählen nur, wenn oben ausdrücklich "Partitur"/"Direktion" steht.
    """
    oben = unten + hoehe * 0.75
    treffer = []
    for z in zeilen:  # von oben nach unten sortiert
        t = finde_stimme(z["text"])
        if t and t[1] >= 0.6:
            treffer.append((z, t[0]))
    if len({stimme_schluessel(s) for _, s in treffer}) >= 3:
        for z, s in treffer:
            if z["y"] >= oben and _PARTITUR.search(s):
                return s
        return ""
    for z, s in treffer:
        if z["y"] >= oben:
            return s
    return ""


def analysiere_pdf(pfad, dateiname=""):
    """Gibt dict mit titel, stimme, komponist, arrangeur, rohtext, quelle, seiten zurück
    (gelesen wird der Kopf der ersten Seite)."""
    info = {"titel": "", "stimme": "", "komponist": "", "arrangeur": "",
            "rohtext": "", "quelle": "keine", "seiten": 0}
    try:
        reader = PdfReader(pfad)
        info["seiten"] = len(reader.pages)
        seite = reader.pages[0]
        zeilen, breite, hoehe, unten, art = _seite_lesen(seite)
        if zeilen:
            info.update(_header_info(zeilen, breite, hoehe, unten))
            info["quelle"] = art
        else:
            text = _saeubern(seite.extract_text() or "")
            if text:
                info["rohtext"] = text[:2000]
    except Exception as e:  # defekte / verschlüsselte PDFs
        info["rohtext"] = f"PDF konnte nicht gelesen werden: {e}"

    datei = _aus_dateiname(dateiname or pfad)
    if not info["stimme"] and datei["stimme"]:
        info["stimme"] = datei["stimme"]
        info["quelle"] = "dateiname" if info["quelle"] == "keine" else info["quelle"]
    if not info["titel"] and datei["titel"]:
        info["titel"] = datei["titel"]
        info["quelle"] = "dateiname" if info["quelle"] == "keine" else info["quelle"]
    return info


def _hat_vollen_kopf(zeilen, breite, hoehe, unten):
    """Steht oben Komponist oder Arrangeur? Das gibt es auf der ersten Seite einer Stimme, nicht auf Folgeseiten."""
    h = _header_info(zeilen, breite, hoehe, unten)
    return bool(h.get("komponist") or h.get("arrangeur"))


def analysiere_sammel_pdf(pfad, dateiname=""):
    """Für PDFs mit mehreren Stimmen eines Stücks (z.B. kompletter Stimmensatz).

    Gibt (info, teile) zurück: info = gemeinsame Kopfdaten (Titel, Komponist, Arrangeur),
    teile = [{"stimme", "von", "bis"}] mit Seitenbereichen (1-basiert). Ist nur eine Stimme
    erkennbar, enthält teile genau einen Eintrag über alle Seiten.
    """
    info = analysiere_pdf(pfad, dateiname)
    teile = []
    try:
        reader = PdfReader(pfad)
        if len(reader.pages) > 1:
            seiten = []
            for seite in reader.pages:
                zeilen, breite, hoehe, unten, art = _seite_lesen(seite)
                s = _stimmen_beginn(zeilen, hoehe, unten) if zeilen else ""
                seiten.append((zeilen, breite, hoehe, unten, art, s,
                               bool(s) and _hat_vollen_kopf(zeilen, breite, hoehe, unten)))
            # Nur in einem Stimmensatz (mehrere verschiedene Stimmen) trennt ein voller Kopf: eine einzelne
            # Partitur mit Titel auf jeder Seite bleibt eine Stimme.
            satz = len({stimme_schluessel(x[5]) for x in seiten if x[5]}) > 1
            for nr, (zeilen, breite, hoehe, unten, art, s, voll) in enumerate(seiten, 1):
                # Voller Kopf (Komponist/Arrangeur wie auf der ersten Seite einer Stimme): hier beginnt eine neue
                # Stimme – auch wenn die Nummer nicht gelesen wurde ("Klarinette in B" für 1. und 2. Klarinette).
                kopf = bool(satz and voll and teile and teile[-1]["stimme"])
                if s and kopf:
                    teile.append({"stimme": s, "von": nr, "bis": nr})
                elif s and teile and teile[-1]["stimme"] and gleiche_stimme(s, teile[-1]["stimme"]):
                    # Folgeseite derselben Stimme (oft kürzer beschriftet: "1. Klarinette" statt "… in B")
                    teile[-1]["bis"] = nr
                    if len(s) > len(teile[-1]["stimme"]):
                        teile[-1]["stimme"] = s          # die ausführlichere Bezeichnung behalten
                elif s and (not teile or stimme_schluessel(s) != stimme_schluessel(teile[-1]["stimme"])):
                    teile.append({"stimme": s, "von": nr, "bis": nr})
                    # fehlende Kopfdaten (z.B. bei Deckblatt) vom Stimmenanfang ergänzen
                    if not (info["komponist"] and info["arrangeur"] and info["quelle"] in ("pdf", "ocr")):
                        h = _header_info(zeilen, breite, hoehe, unten)
                        for feld in ("komponist", "arrangeur"):
                            info[feld] = info[feld] or h[feld]
                        if info["quelle"] not in ("pdf", "ocr") and h["titel"]:
                            info["titel"], info["quelle"] = h["titel"], art
                elif teile:
                    teile[-1]["bis"] = nr
                else:
                    teile.append({"stimme": "", "von": nr, "bis": nr})
    except Exception:
        teile = []
    if len(teile) <= 1:
        return info, [{"stimme": info["stimme"], "von": 1, "bis": max(info["seiten"], 1)}]
    if not teile[0]["stimme"] and teile[0]["von"] == 1:
        teile[0]["stimme"] = "" if gleiche_stimme(info["stimme"], teile[1]["stimme"]) else info["stimme"]
    return info, teile


if __name__ == "__main__":
    import json
    import sys
    for p in sys.argv[1:]:
        info, teile = analysiere_sammel_pdf(p, p)
        print(p)
        print(json.dumps({k: info[k] for k in ("titel", "komponist", "arrangeur", "seiten")}, ensure_ascii=False))
        for t in teile:
            print(f"  S. {t['von']}-{t['bis']}: {t['stimme'] or '(unbekannt)'}")
