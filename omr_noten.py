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


def erkennen(pdf_pfad, programm=None, zeitlimit=ZEITLIMIT):
    """Führt Audiveris für eine PDF aus. Gibt (mxl_bytes, hinweis) zurück oder wirft OmrFehler."""
    programm = programm or audiveris_finden()
    if not programm:
        raise OmrFehler("Audiveris ist nicht installiert.")
    arbeit = tempfile.mkdtemp(prefix="omr-")
    try:
        eingabe = os.path.join(arbeit, "stimme.pdf")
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
            zeilen = [z for z in (ergebnis.stdout + ergebnis.stderr).splitlines()
                      if any(w in z for w in ("WARN", "ERROR", "Exception", "rror"))]
            grund = zeilen[-1].strip() if zeilen else f"keine Noten erkannt (Rückgabewert {ergebnis.returncode})"
            raise OmrFehler(grund[:300])
        hinweis = ""
        if len(dateien) > 1:
            hinweis = f"{len(dateien)} Teile erkannt, nur der erste ist gespeichert."
        with open(dateien[0], "rb") as f:
            return f.read(), hinweis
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
