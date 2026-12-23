"""Notenarchiv dauerhaft auf einem eigenen PC betreiben.

    python server.py

- startet die App mit dem Webserver „waitress“ (statt des Entwicklungsservers von Flask)
- erreichbar im ganzen Netzwerk: http://<Name-oder-IP-des-PCs>:5000 (Tablets, Handys)
- ruft im Hintergrund regelmäßig das Scan-Postfach ab (Intervall unter „E-Mail-Import“)
- erstellt im Hintergrund zu jeder Stimme eine MusicXML-Datei (Notenerkennung, falls Audiveris installiert ist)
- schreibt ein Protokoll nach daten/server.log

Umgebungsvariablen (optional): PORT (Standard 5000), HOST (Standard 0.0.0.0 = ganzes Netzwerk;
127.0.0.1 = nur dieser PC), NOTENARCHIV_DATEN (Speicherort der Daten).
"""
import logging
import os
import socket
import threading
import time
from logging.handlers import RotatingFileHandler

import app as notenarchiv

PORT = int(os.environ.get("PORT", 5000))
HOST = os.environ.get("HOST", "0.0.0.0")

log = logging.getLogger("notenarchiv")


def protokoll_einrichten():
    os.makedirs(notenarchiv.DATEN, exist_ok=True)
    datei = RotatingFileHandler(os.path.join(notenarchiv.DATEN, "server.log"), maxBytes=1_000_000,
                                backupCount=3, encoding="utf-8")
    datei.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%d.%m.%Y %H:%M:%S"))
    logging.basicConfig(level=logging.INFO, handlers=[datei, logging.StreamHandler()])


def mail_schleife(stopp):
    """Alle paar Minuten das Postfach abrufen (Intervall wird jedes Mal neu gelesen)."""
    zuletzt = 0.0
    while not stopp.wait(20):
        try:
            with notenarchiv.app.app_context():
                e = notenarchiv.einstellungen()
                minuten = notenarchiv.mail_intervall(e)
                if not minuten or not notenarchiv.mail_eingerichtet(e) or time.time() - zuletzt < minuten * 60:
                    continue
                zuletzt = time.time()
                for ok, text in notenarchiv.mail_abrufen():
                    (log.info if ok else log.warning)("E-Mail-Import: %s", text)
        except Exception:
            log.exception("E-Mail-Import: unerwarteter Fehler")
            zuletzt = time.time()


def omr_schleife(stopp):
    """Notenerkennung: wartende Stimmen nacheinander in MusicXML übersetzen."""
    import omr_noten
    gemeldet = False
    while not stopp.wait(30):
        if not omr_noten.audiveris_finden():
            if not gemeldet:
                log.info("Notenerkennung: Audiveris nicht gefunden – MusicXML-Dateien werden nicht erstellt.")
                gemeldet = True
            continue
        gemeldet = False
        try:
            with notenarchiv.app.app_context():
                notenarchiv.omr_verarbeiten(ausgabe=lambda t: log.info("Notenerkennung: %s", t), stopp=stopp)
        except Exception:
            log.exception("Notenerkennung: unerwarteter Fehler")


def adressen():
    namen = {socket.gethostname()}
    try:   # eigene Netzwerk-Adresse ermitteln (UDP-"Verbindung" schickt keine Daten)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            namen.add(s.getsockname()[0])
    except OSError:
        pass
    try:
        namen.update(a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    return sorted(n for n in namen if not n.startswith("127."))


def main():
    from waitress import serve

    protokoll_einrichten()
    stopp = threading.Event()
    threading.Thread(target=mail_schleife, args=(stopp,), daemon=True, name="mail-import").start()
    threading.Thread(target=omr_schleife, args=(stopp,), daemon=True, name="omr").start()
    # nach einem Update mit besserer Stimmenerkennung: gespeicherte Stücke einmal nachbessern
    threading.Thread(target=notenarchiv.alle_stuecke_nachbessern, kwargs={"nur_wenn_noetig": True},
                     daemon=True, name="nachbessern").start()
    log.info("Notenarchiv läuft – auf diesem PC: http://localhost:%s", PORT)
    if HOST == "0.0.0.0":
        for a in adressen():
            log.info("  im Netzwerk (Tablets, Handys): http://%s:%s", a, PORT)
    try:
        serve(notenarchiv.app, host=HOST, port=PORT, threads=8)
    finally:
        stopp.set()


if __name__ == "__main__":
    main()
