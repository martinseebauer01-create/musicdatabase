"""Notenerkennung (OMR): PDF einer Stimme -> MusicXML (.mxl) mit Audiveris.

Audiveris (https://github.com/Audiveris/audiveris, frei, AGPL) muss separat installiert sein:
  Windows: Installer „Audiveris-…-windows-x86_64.msi“  -> C:\\Program Files\\Audiveris\\Audiveris.exe
  Ubuntu:  Paket „Audiveris-…-ubuntu24.04-x86_64.deb“  -> /opt/audiveris/bin/Audiveris
           (linux/installieren.sh erledigt das automatisch)
Ein anderer Ort kann mit der Umgebungsvariable AUDIVERIS_CMD angegeben werden.

Die Erkennung dauert je nach Seite 20 Sekunden bis einige Minuten und läuft deshalb im Hintergrund
(server.py) oder von Hand:  python omr_noten.py   (verarbeitet alle wartenden Stimmen)
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ZEITLIMIT = int(os.environ.get("OMR_ZEITLIMIT", 20 * 60))   # Sekunden je Stimme


class OmrFehler(Exception):
    pass


def audiveris_finden():
    kandidaten = [os.environ.get("AUDIVERIS_CMD"), shutil.which("Audiveris"), shutil.which("audiveris"),
                  r"C:\Program Files\Audiveris\Audiveris.exe",
                  os.path.expandvars(r"%LOCALAPPDATA%\Programs\Audiveris\Audiveris.exe"),
                  "/opt/audiveris/bin/Audiveris", "/Applications/Audiveris.app/Contents/MacOS/Audiveris"]
    for k in kandidaten:
        if k and os.path.isfile(k):
            return k
    return None


def ist_musicxml(inhalt):
    """Prüft grob, ob Bytes eine MusicXML-Datei sind. Gibt '.mxl', '.musicxml' oder None zurück."""
    if inhalt[:2] == b"PK":
        try:
            with zipfile.ZipFile(_bytes_io(inhalt)) as z:
                namen = z.namelist()
                if "META-INF/container.xml" in namen or any(n.lower().endswith((".xml", ".musicxml")) for n in namen):
                    return ".mxl"
        except zipfile.BadZipFile:
            return None
        return None
    kopf = inhalt[:4000].decode("utf-8", errors="ignore")
    if "<score-partwise" in kopf or "<score-timewise" in kopf:
        return ".musicxml"
    return None


def _bytes_io(b):
    import io
    return io.BytesIO(b)


AUDIVERIS_DPI = 300            # Audiveris zeichnet PDF-Seiten mit 300 dpi
MAX_PIXEL = 18_000_000         # Audiveris lehnt Seiten über 20 Mio. Pixel ab


def pdf_vorbereiten(quelle, ziel):
    """Seitengröße an das eingescannte Bild anpassen.

    Viele Scanner tragen eine falsche (riesige) Seitengröße ein; Audiveris würde die Seite dann mit
    viel zu vielen Pixeln zeichnen und ablehnen. Die Seite wird so verkleinert, dass sie bei 300 dpi
    höchstens so viele Pixel hat wie der Scan selbst (und nie mehr als MAX_PIXEL)."""
    from pypdf import PdfWriter
    schreiber = PdfWriter(clone_from=quelle)
    geaendert = False
    for seite in schreiber.pages:
        breite, hoehe = float(seite.mediabox.width), float(seite.mediabox.height)
        px_b, px_h = breite / 72 * AUDIVERIS_DPI, hoehe / 72 * AUDIVERIS_DPI
        faktor = 1.0
        try:
            bilder = [b.image.size for b in seite.images]
        except Exception:
            bilder = []
        if len(bilder) == 1:                                   # typischer Scan: ein Bild pro Seite
            faktor = min(faktor, bilder[0][0] / px_b, bilder[0][1] / px_h)
        faktor = min(faktor, (MAX_PIXEL / (px_b * px_h)) ** 0.5)
        if faktor < 0.98:
            seite.scale_by(faktor)
            geaendert = True
    if geaendert:
        with open(ziel, "wb") as f:
            schreiber.write(f)
    else:
        shutil.copyfile(quelle, ziel)
    return geaendert


def _partitur_xml(mxl_bytes):
    with zipfile.ZipFile(_bytes_io(mxl_bytes)) as z:
        haupt = None
        if "META-INF/container.xml" in z.namelist():
            m = re.search(rb'full-path="([^"]+)"', z.read("META-INF/container.xml"))
            haupt = m.group(1).decode() if m else None
        haupt = haupt or next(n for n in z.namelist() if not n.startswith("META-INF") and n.endswith(".xml"))
        return z.read(haupt)


def takte_pruefen(inhalt):
    """Rhythmus-Prüfung: Takte, deren Notenwerte nicht zur Taktart passen (typische Erkennungsfehler:
    übersehene Noten, Triolen, Punktierungen). Gibt (anzahl_takte, [taktnummern]) zurück."""
    from xml.etree import ElementTree as ET
    xml = _partitur_xml(inhalt) if inhalt[:2] == b"PK" else inhalt
    wurzel = ET.fromstring(xml)
    anzahl, auffaellig = 0, []
    for teil in wurzel.findall("part"):
        teiler, schlaege, schlagart = 1, 4, 4
        for takt in teil.findall("measure"):
            attr = takt.find("attributes")
            if attr is not None:
                if (attr.findtext("divisions") or "").strip().isdigit():
                    teiler = int(attr.findtext("divisions"))
                zeit = attr.find("time")
                if zeit is not None and zeit.findtext("beats") and zeit.findtext("beat-type"):
                    try:
                        schlaege = sum(int(x) for x in zeit.findtext("beats").split("+"))
                        schlagart = int(zeit.findtext("beat-type"))
                    except ValueError:
                        pass
            soll = teiler * 4 * schlaege / schlagart
            stand = hoechst = 0
            for e in takt:
                dauer = e.findtext("duration")
                if not (dauer or "").strip().lstrip("-").isdigit():
                    continue
                if e.tag == "note" and e.find("chord") is None and e.find("grace") is None:
                    stand += int(dauer)
                elif e.tag == "backup":
                    stand -= int(dauer)
                elif e.tag == "forward":
                    stand += int(dauer)
                hoechst = max(hoechst, stand)
            anzahl += 1
            # Auftakt (implicit) und unvollständige Takte an Wiederholungen nicht anmahnen, wenn kürzer
            if takt.get("implicit") == "yes":
                continue
            if abs(hoechst - soll) > 0.01:
                auffaellig.append(takt.get("number") or "?")
    return anzahl, auffaellig


def pruefbericht(inhalt):
    """Kurzer Hinweis für die Stimme, z.B. '5 von 106 Takten rhythmisch auffällig: 7, 15, 46 …'."""
    try:
        anzahl, auffaellig = takte_pruefen(inhalt)
    except Exception:
        return ""
    if not auffaellig:
        return f"{anzahl} Takte, Rhythmus überall stimmig."
    liste = ", ".join(auffaellig[:15]) + (" …" if len(auffaellig) > 15 else "")
    return f"{len(auffaellig)} von {anzahl} Takten rhythmisch auffällig – bitte prüfen: Takt {liste}"


def teile_zusammenfuegen(mxl_liste):
    """Mehrere von Audiveris erkannte Teile (z.B. Marsch + Trio) zu einer MusicXML zusammenfügen.
    Die Takte jedes weiteren Teils werden an die Stimme angehängt, mit Doppelstrich davor."""
    from xml.etree import ElementTree as ET
    basis = ET.fromstring(_partitur_xml(mxl_liste[0]))
    teile = basis.findall("part")
    nummer = max([int(m.get("number")) for m in basis.iter("measure") if (m.get("number") or "").isdigit()] or [0])
    for mxl in mxl_liste[1:]:
        weitere = ET.fromstring(_partitur_xml(mxl)).findall("part")
        zuwachs = 0
        for i, teil in enumerate(teile):
            if i >= len(weitere):
                continue
            takte = teil.findall("measure")
            if takte:                                            # Doppelstrich am Ende des bisherigen Teils
                for alt in takte[-1].findall("barline"):
                    if alt.get("location", "right") == "right":
                        takte[-1].remove(alt)
                strich = ET.SubElement(takte[-1], "barline", location="right")
                ET.SubElement(strich, "bar-style").text = "light-light"
            neue = weitere[i].findall("measure")
            for j, takt in enumerate(neue):
                takt.set("number", str(nummer + j + 1))
                if j == 0:                                       # neuer Teil beginnt in neuer Zeile
                    for alt in takt.findall("print"):
                        takt.remove(alt)
                    takt.insert(0, ET.Element("print", {"new-system": "yes"}))
                teil.append(takt)
            zuwachs = max(zuwachs, len(neue))
        nummer += zuwachs
    xml = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(basis, encoding="utf-8")
    puffer = _bytes_io(b"")
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/container.xml", '<?xml version="1.0" encoding="UTF-8"?><container><rootfiles>'
                   '<rootfile full-path="score.xml" media-type="application/vnd.recordare.musicxml+xml"/>'
                   '</rootfiles></container>')
        z.writestr("score.xml", xml)
    return puffer.getvalue()


def erkennen(pdf_pfad, programm=None, zeitlimit=ZEITLIMIT):
    """Führt Audiveris für eine PDF aus. Gibt (mxl_bytes, hinweis) zurück oder wirft OmrFehler."""
    programm = programm or audiveris_finden()
    if not programm:
        raise OmrFehler("Audiveris ist nicht installiert.")
    arbeit = tempfile.mkdtemp(prefix="omr-")
    try:
        eingabe = os.path.join(arbeit, "stimme.pdf")
        try:
            pdf_vorbereiten(pdf_pfad, eingabe)
        except Exception:
            shutil.copyfile(pdf_pfad, eingabe)
        ausgabe = os.path.join(arbeit, "aus")
        os.makedirs(ausgabe)
        befehl = [programm, "-batch", "-transcribe", "-export", "-output", ausgabe, "--", eingabe]
        extra = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        try:
            ergebnis = subprocess.run(befehl, capture_output=True, text=True, errors="replace",
                                      timeout=zeitlimit, cwd=arbeit, **extra)
        except subprocess.TimeoutExpired:
            raise OmrFehler(f"Abgebrochen nach {zeitlimit // 60} Minuten.")
        dateien = sorted(glob.glob(os.path.join(ausgabe, "**", "*.mxl"), recursive=True))
        if not dateien:
            text = ergebnis.stdout + ergebnis.stderr
            bib = re.search(r"Unable to load library '([^']+)'|(lib[\w.+-]+\.so[\w.]*): cannot open shared object", text)
            if bib:
                raise OmrFehler(f"Audiveris startet nicht: Systembibliothek „{bib.group(1) or bib.group(2)}“ fehlt "
                                "(auf dem Server: bash linux/audiveris_bibliotheken.sh).")
            if "OutOfMemoryError" in text:
                raise OmrFehler("Audiveris hatte zu wenig Arbeitsspeicher.")
            ausnahme = re.search(r"Exception in thread \S+ (\S+)", text)
            zeilen = [z.split("|", 1)[-1].strip() for z in (ergebnis.stdout + ergebnis.stderr).splitlines()
                      if z.startswith(("WARN", "ERROR")) and "OCR languages" not in z and "Exit forced" not in z]
            grund = zeilen[0] if zeilen else (f"Audiveris abgebrochen ({ausnahme.group(1)})" if ausnahme
                                              else f"keine Noten erkannt (Rückgabewert {ergebnis.returncode})")
            raise OmrFehler(grund[:300])
        # mehrere Teile (z.B. Trio): name.mvt1.mxl, name.mvt2.mxl … in richtiger Reihenfolge
        dateien.sort(key=lambda d: int((re.search(r"\.mvt(\d+)\.mxl$", d) or [0, 0])[1]))
        inhalte = []
        for d in dateien:
            with open(d, "rb") as f:
                inhalte.append(f.read())
        hinweise = []
        if len(inhalte) == 1:
            ergebnis = inhalte[0]
        else:
            try:
                ergebnis = teile_zusammenfuegen(inhalte)
                hinweise.append(f"{len(inhalte)} Teile (z.B. Trio) zu einer Stimme zusammengefügt.")
            except Exception:
                ergebnis = inhalte[0]
                hinweise.append(f"{len(inhalte)} Teile erkannt, nur der erste ist gespeichert.")
        try:
            anzahl, _ = takte_pruefen(ergebnis)
        except Exception:
            anzahl = 1                       # Prüfung nicht möglich – Datei trotzdem behalten
        if not anzahl:
            raise OmrFehler("Keine Noten erkannt (leeres Ergebnis).")
        hinweise.append(pruefbericht(ergebnis))
        return ergebnis, " ".join(h for h in hinweise if h)
    finally:
        shutil.rmtree(arbeit, ignore_errors=True)


if __name__ == "__main__":
    import app

    if not audiveris_finden():
        print("Audiveris wurde nicht gefunden – bitte installieren (siehe README).")
        sys.exit(1)
    with app.app.app_context():
        n = app.omr_verarbeiten(ausgabe=print)
    print(f"Fertig: {n} Stimme(n) verarbeitet.")
