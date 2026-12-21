"""Texterkennung (OCR) für gescannte Noten – liest nur den Kopfbereich einer Seite.

Benötigt das Programm Tesseract (https://github.com/tesseract-ocr/tesseract) und die
Python-Pakete pytesseract und Pillow. Fehlt etwas davon, liefert ocr_zeilen() None und
die App funktioniert ohne automatische Erkennung weiter (Angaben dann von Hand).

Pfad zu Tesseract: automatisch gesucht, oder über die Umgebungsvariable TESSERACT_CMD.
"""
import os
import re
import shutil
import statistics

KOPF_ANTEIL = 0.13      # oberer Teil der Seite, in dem Titel/Stimme/Komponist stehen
MIN_SICHERHEIT = 60       # Mindest-Konfidenz kurzer Wörter (0–100)
MIN_SICHERHEIT_LANG = 35  # längere Wörter (ab 4 Zeichen) dürfen unsicherer sein ("1.Fligelhorn")

_bereit = None
_sprache = "eng"


def _tesseract_finden():
    kandidaten = [os.environ.get("TESSERACT_CMD"), shutil.which("tesseract"),
                  r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                  os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
                  "/usr/bin/tesseract", "/usr/local/bin/tesseract", "/opt/homebrew/bin/tesseract"]
    for k in kandidaten:
        if k and os.path.exists(k):
            return k
    return None


def verfuegbar():
    """True, wenn OCR benutzt werden kann."""
    global _bereit, _sprache
    if _bereit is None:
        try:
            import pytesseract
            from PIL import Image  # noqa: F401
            pfad = _tesseract_finden()
            if not pfad:
                raise RuntimeError("Tesseract nicht gefunden")
            pytesseract.pytesseract.tesseract_cmd = pfad
            sprachen = set(pytesseract.get_languages(config=""))
            _sprache = "+".join(s for s in ("deu", "eng") if s in sprachen) or "eng"
            _bereit = True
        except Exception:
            _bereit = False
    return _bereit


def _seitenbild(seite):
    """Größtes eingebettetes Bild der Seite (der Scan) als PIL-Bild, sonst None."""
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
    return best


def _korrigieren(text):
    text = re.sub(r"(?<=[a-zäöüß])!(?=\s|$)", "l", text)            # Bummer! -> Bummerl
    text = re.sub(r"(?i)fl(?:ii|i|u|ue)gelhorn", "Flügelhorn", text)  # typische Umlaut-Fehler
    text = re.sub(r"(?i)h(?:ii|i)rner", "Hörner", text)
    text = re.sub(r"(?i)fl(?:6|o)te\b", "Flöte", text)
    return text


def ocr_zeilen(seite):
    """Liest den Kopfbereich einer gescannten PDF-Seite.

    Gibt (zeilen, breite, hoehe, unten) im selben Format wie die Textauswertung in
    pdf_header zurück (y wächst nach oben), oder None, wenn keine OCR möglich ist.
    """
    if not verfuegbar():
        return None
    img = _seitenbild(seite)
    if img is None:
        return None
    import pytesseract
    breite, hoehe = img.size
    kopf = img.convert("L").crop((0, 0, breite, int(hoehe * KOPF_ANTEIL)))
    daten = pytesseract.image_to_data(kopf, lang=_sprache, config="--psm 3",
                                      output_type=pytesseract.Output.DICT)
    # Wörter je erkannter Zeile sammeln
    zeilen_roh = {}
    for i, wort in enumerate(daten["text"]):
        wort = (wort or "").strip()
        try:
            sicher = float(daten["conf"][i])
        except (TypeError, ValueError):
            sicher = -1
        if not wort or sicher < (MIN_SICHERHEIT_LANG if len(wort) >= 4 else MIN_SICHERHEIT):
            continue
        buchstaben = sum(ch.isalpha() for ch in wort)
        if buchstaben < 1 or buchstaben / len(wort) < 0.5:
            continue
        schluessel = (daten["block_num"][i], daten["par_num"][i], daten["line_num"][i])
        zeilen_roh.setdefault(schluessel, []).append({
            "t": wort, "x0": daten["left"][i], "x1": daten["left"][i] + daten["width"][i],
            "top": daten["top"][i], "h": daten["height"][i]})

    zeilen = []
    for woerter in zeilen_roh.values():
        woerter.sort(key=lambda w: w["x0"])
        h = statistics.median(w["h"] for w in woerter)
        # weit auseinanderliegende Wörter sind eigene Textblöcke (Stimme links, Arrangeur rechts)
        bloecke = [[woerter[0]]]
        for w in woerter[1:]:
            if w["x0"] - bloecke[-1][-1]["x1"] > 3 * h:
                bloecke.append([w])
            else:
                bloecke[-1].append(w)
        for b in bloecke:
            text = b[0]["t"]
            for vorher, w in zip(b, b[1:]):
                # sehr kleine Lücke = gesperrt gedrucktes Wort ("St arp arade")
                text += ("" if w["x0"] - vorher["x1"] < 0.22 * h else " ") + w["t"]
            text = _korrigieren(text)
            if sum(ch.isalpha() for ch in text) < 2:
                continue
            top = min(w["top"] for w in b)
            zeilen.append({"text": text, "x0": b[0]["x0"], "x1": b[-1]["x1"],
                           "y": hoehe - top, "s": float(max(w["h"] for w in b))})
    zeilen.sort(key=lambda z: (-z["y"], z["x0"]))
    return zeilen, float(breite), float(hoehe), 0.0
