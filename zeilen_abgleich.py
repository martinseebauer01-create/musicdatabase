"""Zeilenweiser Abgleich zwischen gescannter PDF und erkannter MusicXML.

Im Scan werden je Notenzeile die Taktstriche und Wiederholungszeichen gezählt (einfache Bildauswertung mit Pillow,
ohne Notenerkennung). In der MusicXML werden dieselben Angaben je Zeile (<print new-system>) gezählt. Weicht eine Zeile
ab, wird nur diese Zeile mit aufbereiteten Bildvarianten noch einmal von Audiveris gelesen; passt das neue Ergebnis zum
Scan, ersetzt es die Takte dieser Zeile.
"""
import copy
import glob
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from xml.etree import ElementTree as ET

# ====================================================================== Bild: Notenzeilen, Taktstriche, Wiederholungen


def seitenbilder(pdf_pfad):
    """Je Seite das eingescannte Bild (Graustufen) – None für Seiten ohne Scan (z.B. am Computer gesetzte Noten)."""
    from pypdf import PdfReader
    bilder = []
    for seite in PdfReader(pdf_pfad).pages:
        bestes = None
        try:
            for b in seite.images:
                try:
                    img = b.image
                except Exception:
                    continue
                if bestes is None or img.size[0] * img.size[1] > bestes.size[0] * bestes.size[1]:
                    bestes = img
        except Exception:
            bestes = None
        if bestes is not None and min(bestes.size) < 800:
            bestes = None                       # Logo o.ä., kein Notenscan
        bilder.append(bestes.convert("L") if bestes is not None else None)
    return bilder


def _profil(bild, richtung):
    """Anteil dunkler Pixel je Zeile (richtung='y') oder Spalte ('x'), 0…1. bild: 1 = dunkel (Modus L, 0/255)."""
    from PIL import Image
    if bild.size[0] == 0 or bild.size[1] == 0:
        return []
    klein = bild.resize((1, bild.size[1]) if richtung == "y" else (bild.size[0], 1), Image.BOX)
    return [v / 255 for v in klein.getdata()]


def _laeufe(werte, schwelle, luecke=0):
    """Zusammenhängende Bereiche [(anfang, ende)] mit werte >= schwelle (Lücken bis 'luecke' überbrückt)."""
    bereiche = []
    for i, v in enumerate(werte):
        if v >= schwelle:
            if bereiche and i - bereiche[-1][1] <= luecke + 1:
                bereiche[-1][1] = i
            else:
                bereiche.append([i, i])
    return [tuple(b) for b in bereiche]


def _dunkel(bild, x0, y0, x1, y1):
    """Anteil dunkler Pixel im Rechteck."""
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(bild.size[0], int(x1)), min(bild.size[1], int(y1))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    from PIL import ImageStat
    return ImageStat.Stat(bild.crop((x0, y0, x1, y1))).mean[0] / 255


def _verschiebung(ref, prof, mitte, spanne):
    """Verschiebung v (in Pixeln) mit größter Übereinstimmung ref[y] ~ prof[y+v], gesucht in mitte±spanne."""
    bester, wert = mitte, -1.0
    n = len(ref)
    for v in range(int(mitte - spanne), int(mitte + spanne) + 1):
        summe = 0.0
        for y in range(max(0, -v), min(n, len(prof) - v)):
            summe += ref[y] * prof[y + v]
        if summe > wert:
            bester, wert = v, summe
    return bester, wert


def _neigung(schwarz, s):
    """Neigung (Pixel je Pixel) eines Notensystems: Linienmuster in Streifen links/rechts der Mitte verfolgen."""
    d = s["abstand"]
    bb = schwarz.size[0]
    y0, y1 = int(s["oben"] - 2 * d), int(s["unten"] + 2 * d) + 1
    breite = max(16, bb // 20)
    mitte_x = s["mitte_x"]
    ref = _profil(schwarz.crop((mitte_x - breite // 2, y0, mitte_x + breite // 2, y1)), "y")
    energie = sum(v * v for v in ref) or 1
    punkte = [(mitte_x, 0)]
    for richtung in (-1, 1):
        v, x = 0, mitte_x
        while True:
            x += richtung * breite
            if x - breite // 2 < 0 or x + breite // 2 > bb:
                break
            band = schwarz.crop((x - breite // 2, y0 - int(d), x + breite // 2, y1 + int(d)))
            prof = _profil(band, "y")
            v_neu, wert = _verschiebung(ref, prof, v + int(d), max(2, d * 0.4))
            if wert < 0.5 * energie:                            # Ende des Systems
                break
            v = v_neu - int(d)
            punkte.append((x, v))
    if len(punkte) < 3:
        return 0.0
    n = len(punkte)
    mx = sum(p[0] for p in punkte) / n
    my = sum(p[1] for p in punkte) / n
    nenner = sum((p[0] - mx) ** 2 for p in punkte) or 1
    return sum((p[0] - mx) * (p[1] - my) for p in punkte) / nenner


def notenzeilen(graubild, mit_bild=False):
    """Findet die Notensysteme (5 Linien) einer Seite und wertet jedes aus.

    Jede Zeile wird für sich gerade ausgerichtet (Scans sind oft gewölbt/schief).
    Rückgabe: Liste von Zeilen {oben, unten, abstand, links, rechts, takte, vor, zurueck, striche, ausschnitt}."""
    import math
    from PIL import Image
    schwarz = graubild.point(lambda v: 255 if v < 150 else 0)           # 255 = Tinte
    bb, hh = schwarz.size
    # Systeme in einem schmalen Streifen in der Mitte suchen (dort stört die Neigung kaum)
    mitte_x = bb // 2
    streifen = schwarz.crop((mitte_x - bb // 12, 0, mitte_x + bb // 12, hh))
    linien = [((a + e) / 2, e - a + 1) for a, e in _laeufe(_profil(streifen, "y"), 0.45)]
    systeme, i = [], 0
    while i + 4 < len(linien):
        ys = [linien[i + k][0] for k in range(5)]
        abst = [ys[k + 1] - ys[k] for k in range(4)]
        d = sum(abst) / 4
        if 7 <= d <= 80 and max(abst) - min(abst) <= max(2.5, 0.2 * d):
            dicke = max(linien[i + k][1] for k in range(5))
            systeme.append({"oben": ys[0], "unten": ys[4], "abstand": d, "dicke": dicke, "mitte_x": mitte_x})
            i += 5
        else:
            i += 1
    ergebnis = []
    for s in systeme:
        d = s["abstand"]
        steigung = _neigung(schwarz, s)
        winkel = math.degrees(math.atan(steigung))
        # Ausschnitt um das System, um die Mitte gerade gedreht
        rand = 5 * d + abs(steigung) * bb / 2
        kasten = (0, max(0, int(s["oben"] - rand)), bb, min(hh, int(s["unten"] + rand)))
        band = schwarz.crop(kasten).rotate(winkel, resample=Image.NEAREST, fillcolor=0,
                                           center=(mitte_x, (s["oben"] + s["unten"]) / 2 - kasten[1]))
        z = {"oben": s["oben"] - kasten[1], "unten": s["unten"] - kasten[1], "abstand": d,
             "dicke": max(2, round(s["dicke"])), "kasten": kasten, "winkel": winkel}
        _zeile_auswerten(band, z)
        if mit_bild:
            z["bild"] = graubild.crop(kasten).rotate(winkel, resample=Image.BICUBIC, fillcolor=255,
                                                     center=(mitte_x, (s["oben"] + s["unten"]) / 2 - kasten[1]))
        ergebnis.append(z)
    return ergebnis


def _zeile_auswerten(schwarz, s):
    d, oben, unten = s["abstand"], s["oben"], s["unten"]
    halb = s["dicke"] / 2 + 1
    # Ausdehnung der Notenlinien: Spalten, in denen mindestens 3 der 5 Linien Tinte haben
    profile = []
    for k in range(5):
        y = oben + k * d
        profile.append(_profil(schwarz.crop((0, int(y - halb), schwarz.size[0], int(y + halb) + 1)), "x"))
    treffer = [sum(1 for p in profile if p[x] > 0.2) / 5 for x in range(schwarz.size[0])]
    laeufe = [l for l in _laeufe(treffer, 0.6, luecke=int(d)) if l[1] - l[0] > 6 * d]
    if not laeufe:
        s.update(links=0, rechts=0, takte=0, vor=0, zurueck=0, striche=[], zeichen=[])
        return
    links, rechts = laeufe[0][0], laeufe[-1][1]
    s["links"], s["rechts"] = links, rechts
    # senkrechte Striche über die ganze Systemhöhe
    from PIL import ImageFilter
    # dünne, leicht gebrochene Striche: vorher waagrecht um 1 Pixel verbreitern
    feld = schwarz.crop((links, int(oben - halb), rechts + 1, int(unten + halb) + 1)).filter(ImageFilter.MaxFilter(3))
    voll = _profil(feld, "x")
    dick = schwarz.filter(ImageFilter.MaxFilter(3))
    kandidaten = []
    for x0, x1 in _laeufe(voll, 0.82):
        xa, xb = links + x0, links + x1 + 1
        if xb - xa > 0.9 * d:                                   # zu breit: Balken/Text, kein Strich
            continue
        # Notenhälse ragen über das System hinaus (zum Notenkopf), Taktstriche enden genau an den Außenlinien
        ueber = _saeule(schwarz, xa - 1, xb + 1, oben - 0.7 * d, oben - 0.2 * d)
        unter = _saeule(schwarz, xa - 1, xb + 1, unten + 0.2 * d, unten + 0.7 * d)
        if ueber > 0.8 or unter > 0.8:          # Bögen/Gabeln kreuzen nur dünn, Hälse füllen das Fenster
            continue
        # Notenhals: irgendwo längs des Strichs sitzt direkt daneben ein Notenkopf
        # Taktstriche sind bis an die Außenlinien durchgezogen; ein Hals an einer Note im Zwischenraum beginnt erst
        # in der Mitte des Zwischenraums
        lo, lu = _lokale_aussenlinien(schwarz, xa, xb, oben, unten, d)
        oben_da = _saeule(dick, xa, xb, lo + 0.15 * d, lo + 0.35 * d) >= 0.5
        unten_da = _saeule(dick, xa, xb, lu - 0.35 * d, lu - 0.15 * d) >= 0.5
        if not oben_da and not unten_da:
            continue
        # Lücke an einem Ende: Hals, wenn dort ein (auch hohler) Notenkopf anliegt, sonst gebrochener Taktstrich
        if not (oben_da and unten_da):
            # Lücke an einem Ende: Hals einer Note (Kopf an einem der beiden Enden), sonst gebrochener Taktstrich
            y0 = int(lo - 1.0 * d)
            spalte = _profil(dick.crop((int(xa), y0, max(int(xa) + 1, int(xb)), int(lu + 1.0 * d) + 1)), "y")
            lauf = int(0.4 * d)
            anfang = next((i for i in range(len(spalte)) if all(v >= 0.5 for v in spalte[i:i + lauf])), 0)
            ende = next((i for i in range(len(spalte) - 1, -1, -1)
                         if all(v >= 0.5 for v in spalte[max(0, i - lauf):i + 1])), len(spalte) - 1)
            if _kopf_am_ende(schwarz, xa, xb, y0 + anfang + 0.3 * d, d) or _kopf_am_ende(schwarz, xa, xb, y0 + ende - 0.3 * d, d):
                continue
        if xb - xa < 0.3 * d and _kopf_daneben(schwarz, xa, xb, oben, unten, d):
            continue
        kandidaten.append([xa, xb])
    # nahe Striche (Doppelstrich, Schlussstrich, Wiederholung) zu einer Gruppe
    gruppen = []
    for k in kandidaten:
        if gruppen and k[0] - gruppen[-1][1] <= 1.0 * d:
            gruppen[-1][1] = k[1]
        else:
            gruppen.append(list(k))
    takte, vor, zurueck, striche, erster = 0, 0, 0, [], True
    zeichen = []            # je Takt der Zeile: (‖: am Anfang, :‖ am Ende)
    vor_offen = False       # ‖: gleich am Zeilenanfang gilt für den ersten Takt
    for xa, xb in gruppen:
        if xa < links + 0.8 * d:                                # Strich am Zeilenanfang (Systemklammer)
            continue
        rechts_punkte = _punkte(schwarz, s, xb, +1)
        links_punkte = _punkte(schwarz, s, xa, -1)
        vor += rechts_punkte
        zurueck += links_punkte
        # ‖: gleich nach Schlüssel/Vorzeichen beendet keinen Takt
        if erster and rechts_punkte and not links_punkte and xa < links + 15 * d:
            erster = False
            vor_offen = True
            continue
        erster = False
        takte += 1
        striche.append(round((xa + xb) / 2))
        zeichen.append([vor_offen, bool(links_punkte)])
        vor_offen = bool(rechts_punkte)
    # Zeilen ohne Schlussstrich am Ende sind selten; meist steht dort nur der Tonartwechsel nach einem Doppelstrich
    if not striche:
        takte = 1
        zeichen = [[vor_offen, False]]
    s.update(takte=takte, vor=vor, zurueck=zurueck, striche=striche, zeichen=zeichen)


def _kopf_daneben(schwarz, xa, xb, oben, unten, d):
    """Sitzt direkt neben dem Strich ein (gefüllter) Notenkopf? Dann ist es ein Hals."""
    y = oben - 1.0 * d
    while y <= unten + 1.0 * d:
        for x0, x1 in ((xa - 0.55 * d, xa - 0.05 * d), (xb + 0.05 * d, xb + 0.55 * d)):
            if _dunkel(schwarz, x0, y - 0.3 * d, x1, y + 0.3 * d) > 0.6:
                return True
        y += 0.25 * d
    return False


def _lokale_aussenlinien(schwarz, xa, xb, oben, unten, d):
    """Lage der obersten/untersten Notenlinie direkt neben einem Strich (Zeilen sind oft leicht gebogen)."""
    for x0, x1 in ((xa - 0.7 * d, xa - 0.15 * d), (xb + 0.15 * d, xb + 0.7 * d)):
        y0 = int(oben - 0.4 * d)
        prof = _profil(schwarz.crop((max(0, int(x0)), y0, max(1, int(x1)), int(unten + 0.4 * d) + 1)), "y")
        linien = [y0 + (a + e) / 2 for a, e in _laeufe(prof, 0.7)]
        # die Linien, die der erwarteten Lage am nächsten sind (darunter/darüber können Gabeln, Balken liegen)
        lo = min(linien, key=lambda y: abs(y - oben), default=None)
        lu = min(linien, key=lambda y: abs(y - unten), default=None)
        if lo is not None and abs(lo - oben) < 0.4 * d and abs(lu - unten) < 0.4 * d:
            return lo, lu
    return oben, unten


def _kopf_am_ende(schwarz, xa, xb, y, d):
    for x0, x1 in ((xa - 1.1 * d, xa), (xb, xb + 1.1 * d)):
        if _dunkel(schwarz, x0, y - 0.45 * d, x1, y + 0.45 * d) > 0.3:
            return True
    return False


def _saeule(bild, x0, x1, y0, y1):
    """Höchster Tintenanteil einer einzelnen Spalte im Rechteck (dünne senkrechte Linien)."""
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(bild.size[0], int(x1)), min(bild.size[1], int(y1))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return max(_profil(bild.crop((x0, y0, x1, y1)), "x"))


def _punkte(schwarz, s, x, richtung):
    """Wiederholungspunkte (in den beiden mittleren Zwischenräumen) neben einem Taktstrich?"""
    d, oben = s["abstand"], s["oben"]
    g = max(2, 0.32 * d)
    for schritt in range(0, int(1.1 * d), max(1, int(d / 8))):
        mx = x + richtung * (0.25 * d + schritt)
        a = _dunkel(schwarz, mx - g / 2, oben + 1.5 * d - g / 2, mx + g / 2, oben + 1.5 * d + g / 2)
        b = _dunkel(schwarz, mx - g / 2, oben + 2.5 * d - g / 2, mx + g / 2, oben + 2.5 * d + g / 2)
        if a > 0.5 and b > 0.5:
            # klein: in den äußeren Zwischenräumen an gleicher Stelle nichts (sonst Notenköpfe/Akkord)
            c = _dunkel(schwarz, mx - g / 2, oben + 0.5 * d - g / 2, mx + g / 2, oben + 0.5 * d + g / 2)
            e = _dunkel(schwarz, mx - g / 2, oben + 3.5 * d - g / 2, mx + g / 2, oben + 3.5 * d + g / 2)
            if c < 0.4 and e < 0.4:
                return 1
    return 0


# ====================================================================== MusicXML: Zeilen


def _xml_bytes(inhalt):
    if inhalt[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(inhalt)) as z:
            haupt = None
            if "META-INF/container.xml" in z.namelist():
                m = re.search(rb'full-path="([^"]+)"', z.read("META-INF/container.xml"))
                haupt = m.group(1).decode() if m else None
            haupt = haupt or next(n for n in z.namelist() if not n.startswith("META-INF") and n.endswith(".xml"))
            return z.read(haupt)
    return inhalt


def _mehrtakt(takt):
    for a in takt.findall("attributes"):
        t = a.findtext("measure-style/multiple-rest")
        if t and t.strip().isdigit():
            return int(t)
    return 1


def _pausentakt(takt):
    return not any(n.find("pitch") is not None or n.find("unpitched") is not None for n in takt.findall("note"))


def xml_zeilen(wurzel):
    """Zeilen der (ersten) Stimme: [{takte:[measure-Elemente], anzahl, vor, zurueck, seite}]."""
    teil = wurzel.find("part")
    if teil is None:
        return []
    zeilen, seite = [], 0
    takte = teil.findall("measure")
    i = 0
    while i < len(takte):
        t = takte[i]
        druck = t.find("print")
        neu_seite = druck is not None and druck.get("new-page") == "yes"
        if not zeilen or neu_seite or (druck is not None and druck.get("new-system") == "yes"):
            if zeilen and neu_seite:
                seite += 1
            zeilen.append({"takte": [], "einheiten": [], "anzahl": 0, "vor": 0, "zurueck": 0, "seite": seite})
            # bei Audiveris beginnt jede Seite mit <print new-page> oder ohne print im ersten Takt der Datei
        z = zeilen[-1]
        z["takte"].append(t)
        z["einheiten"].append([t, t])
        z["anzahl"] += 1
        for bl in t.findall("barline"):
            for r in bl.findall("repeat"):
                if r.get("direction") == "forward":
                    z["vor"] += 1
                elif r.get("direction") == "backward":
                    z["zurueck"] += 1
        n = _mehrtakt(t)
        i += 1
        # von einer Mehrtaktpause abgedeckte (leere) Folgetakte zählen im Bild nicht
        k = 1
        while k < n and i < len(takte) and _pausentakt(takte[i]) and takte[i].find("print") is None:
            z["takte"].append(takte[i])
            z["einheiten"][-1][1] = takte[i]
            i += 1
            k += 1
    return zeilen


def _nummer(takt):
    return takt.get("number") or "?"


# ====================================================================== Abgleich


def abgleichen(pdf_pfad, inhalt, seiten=None, mit_bild=False):
    """Vergleicht Scan und MusicXML zeilenweise.

    Rückgabe: {"zeilen": [{nr, seite, pdf_takte, xml_takte, pdf_wdh, xml_wdh, von, bis, ok}], "hinweis": str}
    oder {"zeilen": [], "hinweis": "..."} wenn kein Abgleich möglich ist."""
    seiten = seiten if seiten is not None else seitenbilder(pdf_pfad)
    if not any(seiten):
        return {"zeilen": [], "hinweis": "Kein Scan in der PDF – Zeilenabgleich nur bei eingescannten Noten."}
    bild_zeilen = []
    for nr, bild in enumerate(seiten):
        if bild is None:
            continue
        for z in notenzeilen(bild, mit_bild=mit_bild):
            z["seite"] = nr
            bild_zeilen.append(z)
    wurzel = ET.fromstring(_xml_bytes(inhalt))
    xz = xml_zeilen(wurzel)
    if len(wurzel.findall("part")) != 1:
        return {"zeilen": [], "hinweis": "Mehrere Stimmen in einer Datei – kein Zeilenabgleich."}
    if len(bild_zeilen) != len(xz):
        return {"zeilen": [], "hinweis": f"Zeilen passen nicht zusammen (Scan: {len(bild_zeilen)} Notenzeilen, "
                                         f"erkannt: {len(xz)}) – bitte selbst vergleichen."}
    ergebnis = []
    for nr, (b, x) in enumerate(zip(bild_zeilen, xz), start=1):
        ok = b["takte"] == x["anzahl"] and b["vor"] == x["vor"] and b["zurueck"] == x["zurueck"]
        ergebnis.append({"nr": nr, "seite": b["seite"] + 1, "pdf_takte": b["takte"], "xml_takte": x["anzahl"],
                         "pdf_vor": b["vor"], "xml_vor": x["vor"], "pdf_zurueck": b["zurueck"],
                         "xml_zurueck": x["zurueck"], "von": _nummer(x["takte"][0]), "bis": _nummer(x["takte"][-1]),
                         "ok": ok, "_bild": b})
    return {"zeilen": ergebnis, "hinweis": ""}


def beschreibung(z):
    """Kurztext einer abweichenden Zeile, z.B. 'im Scan 9 Takte, erkannt 7 · ‖: fehlt'."""
    teile = []
    if z["pdf_takte"] != z["xml_takte"]:
        fehlen = z["pdf_takte"] - z["xml_takte"]
        teile.append(f"im Scan {z['pdf_takte']} Takte, erkannt {z['xml_takte']}"
                     + (f" ({fehlen} fehl{'t' if fehlen == 1 else 'en'})" if fehlen > 0 else ""))
    for zeichen, pdf, xml in (("‖:", z["pdf_vor"], z["xml_vor"]), (":‖", z["pdf_zurueck"], z["xml_zurueck"])):
        if pdf > xml:
            teile.append(f"{zeichen} fehlt" if pdf - xml == 1 else f"{pdf - xml}× {zeichen} fehlen")
        elif xml > pdf:
            teile.append(f"{zeichen} zu viel")
    return " · ".join(teile)


# ====================================================================== Auffällige Zeilen neu erkennen

VARIANTEN = (("vergroessert", 1.5), ("scharf", 2.0))


def _variante(bild, z, art, faktor):
    """Bildvariante einer Notenzeile für einen zweiten Erkennungsversuch."""
    from PIL import Image, ImageFilter, ImageOps
    d = z["abstand"]
    oben, unten = max(0, int(z["oben"] - 3 * d)), min(bild.size[1], int(z["unten"] + 3 * d))
    aus = bild.crop((0, oben, bild.size[0], unten))
    aus = ImageOps.autocontrast(aus, cutoff=1)
    aus = aus.resize((int(aus.size[0] * faktor), int(aus.size[1] * faktor)), Image.LANCZOS)
    if art == "scharf":
        aus = aus.filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=3))
        aus = aus.point(lambda v: 0 if v < 170 else 255)
    rand = int(2 * d * faktor)                                   # weißer Rand rundum
    return ImageOps.expand(aus, border=rand, fill=255)


def _audiveris(programm, bilder, arbeit, zeitlimit):
    """Erkennt mehrere Bilder in einem Audiveris-Lauf. Rückgabe {name: mxl_bytes}."""
    ausgabe = os.path.join(arbeit, "aus")
    os.makedirs(ausgabe, exist_ok=True)
    befehl = [programm, "-batch", "-transcribe", "-export", "-output", ausgabe, "--"] + bilder
    extra = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        subprocess.run(befehl, capture_output=True, text=True, errors="replace", timeout=zeitlimit, cwd=arbeit, **extra)
    except subprocess.TimeoutExpired:
        pass
    ergebnis = {}
    for pfad in bilder:
        name = os.path.splitext(os.path.basename(pfad))[0]
        dateien = sorted(glob.glob(os.path.join(ausgabe, "**", name + "*.mxl"), recursive=True))
        if dateien:
            with open(dateien[0], "rb") as f:
                ergebnis[name] = f.read()
    return ergebnis


def _teiler_vor(teil, takt):
    """divisions, die am Anfang von 'takt' gelten."""
    teiler = 1
    for t in teil.findall("measure"):
        if t is takt:
            break
        for a in t.findall("attributes"):
            if (a.findtext("divisions") or "").strip().isdigit():
                teiler = int(a.findtext("divisions"))
    return teiler


_ATTR_FOLGE = ["footnote", "level", "divisions", "key", "time", "staves", "part-symbol", "instruments", "clef",
               "staff-details", "transpose", "for-part", "directive", "measure-style"]


def _attribute_setzen(takt, element):
    """Element in die <attributes> am Taktanfang einfügen (MusicXML-Reihenfolge beachten)."""
    attr = next((k for k in takt if k.tag == "attributes"), None)
    if attr is None:
        attr = ET.Element("attributes")
        pos = 1 if len(takt) and takt[0].tag == "print" else 0
        takt.insert(pos, attr)
    for alt in attr.findall(element.tag):
        attr.remove(alt)
    rang = _ATTR_FOLGE.index(element.tag)
    pos = next((i for i, k in enumerate(attr) if k.tag in _ATTR_FOLGE and _ATTR_FOLGE.index(k.tag) > rang), len(attr))
    attr.insert(pos, element)


def _zeile_ersetzen(teil, alte, neue_wurzel):
    """Ersetzt die Takte 'alte' (eine Zeile) im Teil durch die Takte der neu erkannten Zeile."""
    neu_teil = neue_wurzel.find("part")
    neue = [copy.deepcopy(t) for t in neu_teil.findall("measure")]
    if not neue:
        return False
    alle = list(teil)
    start = alle.index(alte[0])
    teiler_alt = _teiler_vor(teil, alte[0])
    for a in alte[0].findall("attributes"):
        if (a.findtext("divisions") or "").strip().isdigit():
            teiler_alt = int(a.findtext("divisions"))
    nach = alle[start + len(alte)] if start + len(alte) < len(alle) else None
    teiler_neu = 1
    for a in neue[0].findall("attributes"):
        if (a.findtext("divisions") or "").strip().isdigit():
            teiler_neu = int(a.findtext("divisions"))
    for t in neue:
        for p in t.findall("print"):
            t.remove(p)
        for n in t.findall("note"):                           # Verweise auf Instrumente der Zeilendatei
            for k in n.findall("instrument"):
                n.remove(k)
        t.attrib.pop("width", None)
    erster = neue[0]
    # Schlüssel/Tonart/Taktart am Zeilenanfang wiederholt Audiveris nur; es gelten die bisherigen Angaben
    for a in erster.findall("attributes"):
        for k in list(a):
            if k.tag in ("key", "time", "clef"):
                a.remove(k)
        if not len(a):
            erster.remove(a)
    for a in alte[0].findall("attributes"):
        for k in a:
            if k.tag != "divisions":
                _attribute_setzen(erster, copy.deepcopy(k))
    div = ET.Element("divisions")
    div.text = str(teiler_neu)
    _attribute_setzen(erster, div)
    for p in reversed(alte[0].findall("print")):
        erster.insert(0, copy.deepcopy(p))
    if alte[0].get("implicit") != "yes":
        erster.attrib.pop("implicit", None)
    # danach wieder die bisherige Unterteilung
    if nach is not None and nach.tag == "measure" and teiler_neu != teiler_alt and not any(
            (a.findtext("divisions") or "").strip() for a in nach.findall("attributes")):
        div = ET.Element("divisions")
        div.text = str(teiler_alt)
        _attribute_setzen(nach, div)
    for t in alte:
        teil.remove(t)
    for i, t in enumerate(neue):
        teil.insert(start + i, t)
    return True


def _barline(takt, ort, anlegen):
    for b in takt.findall("barline"):
        if b.get("location", "right") == ort:
            return b
    if not anlegen:
        return None
    b = ET.Element("barline", location=ort)
    if ort == "left":
        pos = next((i for i, k in enumerate(takt) if k.tag not in ("print", "attributes")), len(takt))
        takt.insert(pos, b)
    else:
        takt.append(b)
    return b


def _stil(b, stil):
    st = b.find("bar-style")
    if st is None:
        st = ET.Element("bar-style")
        b.insert(0, st)
    st.text = stil


def wiederholungen_uebernehmen(xml_zeile, bild_zeile):
    """Setzt ‖: und :‖ einer Zeile so, wie sie im Scan stehen (nur wenn die Taktzahl übereinstimmt)."""
    einheiten, zeichen = xml_zeile["einheiten"], bild_zeile.get("zeichen") or []
    if len(einheiten) != len(zeichen):
        return False
    for (erster, letzter), (vor, zurueck) in zip(einheiten, zeichen):
        for takt, ort, richtung, soll, stil in ((erster, "left", "forward", vor, "heavy-light"),
                                                (letzter, "right", "backward", zurueck, "light-heavy")):
            b = _barline(takt, ort, soll)
            if b is None:
                continue
            da = [r for r in b.findall("repeat") if r.get("direction") == richtung]
            if soll and not da:
                _stil(b, stil)
                b.append(ET.Element("repeat", direction=richtung))
            elif not soll and da:
                for r in da:
                    b.remove(r)
                if b.find("ending") is None and b.find("repeat") is None:
                    takt.remove(b)
                elif b.find("repeat") is None:
                    _stil(b, "regular")
    return True


def neu_nummerieren(teil):
    nr = None
    for t in teil.findall("measure"):
        if t.get("implicit") == "yes":
            continue
        if nr is None:
            nr = int(t.get("number")) if (t.get("number") or "").isdigit() else 1
        t.set("number", str(nr))
        nr += 1


def als_mxl(wurzel):
    xml = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(wurzel, encoding="utf-8")
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/container.xml", '<?xml version="1.0" encoding="UTF-8"?><container><rootfiles>'
                   '<rootfile full-path="score.xml" media-type="application/vnd.recordare.musicxml+xml"/>'
                   '</rootfiles></container>')
        z.writestr("score.xml", xml)
    return puffer.getvalue()


def _bericht(abgleich):
    return [{k: v for k, v in z.items() if not k.startswith("_")} for z in abgleich["zeilen"]]


def nachbessern(pdf_pfad, inhalt, programm, zeitlimit=900, ausgabe=None):
    """Zeilenabgleich und – wo nötig – gezielte Neuerkennung einzelner Zeilen.

    Rückgabe (inhalt, bericht): inhalt ist die (ggf. verbesserte) MusicXML, bericht ein dict
    {"zeilen": [...], "hinweis": str, "nachgebessert": n, "abweichend": n}."""
    seiten = seitenbilder(pdf_pfad)
    abgleich = abgleichen(pdf_pfad, inhalt, seiten=seiten, mit_bild=True)
    zeilen = abgleich["zeilen"]
    if not any(not z["ok"] for z in zeilen):
        return inhalt, _zusammenfassen(abgleich)
    auffaellig = [z for z in zeilen if not z["ok"] and z["pdf_takte"] != z["xml_takte"]] if programm else []
    wurzel = ET.fromstring(_xml_bytes(inhalt))
    teil = wurzel.find("part")
    xz = xml_zeilen(wurzel)
    arbeit = tempfile.mkdtemp(prefix="zeilen-")
    try:
        bilder = []
        for z in auffaellig:
            for art, faktor in VARIANTEN:
                pfad = os.path.join(arbeit, f"zeile{z['nr']:03d}_{art}.png")
                _variante(z["_bild"]["bild"], z["_bild"], art, faktor).save(pfad)
                bilder.append(pfad)
        if ausgabe and auffaellig:
            ausgabe(f"{len(auffaellig)} auffällige Zeile(n) werden neu erkannt …")
        ergebnisse = _audiveris(programm, bilder, arbeit, zeitlimit) if bilder else {}
        geaendert = False
        for z in auffaellig:
            b = z["_bild"]
            for art, _ in VARIANTEN:
                mxl = ergebnisse.get(f"zeile{z['nr']:03d}_{art}")
                if not mxl:
                    continue
                try:
                    neu = ET.fromstring(_xml_bytes(mxl))
                except ET.ParseError:
                    continue
                nz = xml_zeilen(neu)
                if not nz:
                    continue
                anzahl = sum(x["anzahl"] for x in nz)
                vor = sum(x["vor"] for x in nz)
                zurueck = sum(x["zurueck"] for x in nz)
                if (anzahl, vor, zurueck) == (b["takte"], b["vor"], b["zurueck"]):
                    if _zeile_ersetzen(teil, xz[z["nr"] - 1]["takte"], neu):
                        z.update(ok=True, nachgebessert=True, xml_takte=anzahl, xml_vor=vor, xml_zurueck=zurueck)
                        geaendert = True
                        break
        # Taktzahl stimmt, nur Wiederholungszeichen fehlen/zuviel: aus dem Scan übernehmen
        aktuell = xml_zeilen(wurzel)
        for z in zeilen:
            if z["ok"] or len(aktuell) != len(zeilen):
                continue
            x = aktuell[z["nr"] - 1]
            if x["anzahl"] == z["_bild"]["takte"] and wiederholungen_uebernehmen(x, z["_bild"]):
                z.update(ok=True, nachgebessert=True, wdh_gesetzt=True, xml_vor=z["pdf_vor"], xml_zurueck=z["pdf_zurueck"])
                geaendert = True
        if geaendert:
            neu_nummerieren(teil)
            inhalt = als_mxl(wurzel)
            # Taktnummern der Zeilen neu bestimmen
            for z, x in zip(zeilen, xml_zeilen(wurzel)):
                z["von"], z["bis"] = _nummer(x["takte"][0]), _nummer(x["takte"][-1])
        return inhalt, _zusammenfassen(abgleich)
    finally:
        shutil.rmtree(arbeit, ignore_errors=True)


def _zusammenfassen(abgleich):
    zeilen = _bericht(abgleich)
    for z in zeilen:
        z["text"] = "" if z["ok"] else beschreibung(z)
    return {"zeilen": zeilen, "hinweis": abgleich["hinweis"],
            "nachgebessert": sum(1 for z in zeilen if z.get("nachgebessert")),
            "abweichend": sum(1 for z in zeilen if not z["ok"])}


def kurztext(bericht):
    """Ein Satz für die Meldung der Stimme."""
    if not bericht or not bericht.get("zeilen"):
        return (bericht or {}).get("hinweis", "")
    zeilen = bericht["zeilen"]
    teile = [f"Zeilenabgleich mit dem Scan: {len(zeilen)} Zeilen"]
    neu = sum(1 for z in zeilen if z.get("nachgebessert") and not z.get("wdh_gesetzt"))
    wdh = sum(1 for z in zeilen if z.get("wdh_gesetzt"))
    if neu:
        teile.append(f"{neu} neu erkannt und eingesetzt")
    if wdh:
        teile.append(f"in {wdh} Wiederholungszeichen aus dem Scan ergänzt")
    ab = [z for z in zeilen if not z["ok"]]
    if ab:
        teile.append(f"{len(ab)} weich{'t' if len(ab) == 1 else 'en'} ab (Takt "
                     + ", ".join(f"{z['von']}–{z['bis']}" for z in ab[:6]) + ")")
    elif not neu and not wdh:
        teile.append("Taktzahl und Wiederholungen stimmen überall")
    return ", ".join(teile) + "."
