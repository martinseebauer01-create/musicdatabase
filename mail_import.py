"""E-Mail-Import: Scans, die der Drucker per E-Mail schickt, ins Notenarchiv übernehmen.

Der Drucker scannt an eine eigene Adresse (z.B. noten.kapelle@…). Die App holt neue Mails per
IMAP ab, nimmt nur Mails von freigegebenen Absendern, liest angehängte PDFs ein und legt sie
unter „Prüfen“ ab. Welche Mails schon verarbeitet sind, merkt sie sich über die IMAP-UID –
es spielt also keine Rolle, ob jemand die Mail im Mailprogramm schon gelesen hat.

Zeitgesteuert (z.B. als „Scheduled Task“ auf PythonAnywhere oder per Windows-Aufgabenplanung):
    python mail_import.py
"""
import email
import imaplib
from email import policy
from email.utils import parseaddr

MAX_GROESSE = 60 * 1024 * 1024   # größere Anhänge werden übersprungen


def _ist_pdf(teil):
    name = (teil.get_filename() or "").lower()
    return teil.get_content_type() == "application/pdf" or name.endswith(".pdf")


def pdf_anhaenge(nachricht):
    """[(dateiname, bytes)] aller PDF-Anhänge einer Mail."""
    ergebnis = []
    for nr, teil in enumerate(nachricht.walk(), 1):
        if teil.is_multipart() or not _ist_pdf(teil):
            continue
        inhalt = teil.get_payload(decode=True) or b""
        if not inhalt or len(inhalt) > MAX_GROESSE:
            continue
        name = teil.get_filename() or f"Scan {nr}.pdf"
        if not name.lower().endswith(".pdf"):
            name += ".pdf"
        ergebnis.append((name, inhalt))
    return ergebnis


def absender_erlaubt(adresse, erlaubt):
    """erlaubt: Liste von Adressen oder Domains ("@kapelle.at"). Leer = niemand (Schutz vor Fremden)."""
    adresse = (adresse or "").strip().lower()
    for e in erlaubt:
        e = e.strip().lower()
        if e and (adresse == e or (e.startswith("@") and adresse.endswith(e))):
            return True
    return False


def abrufen(einstellung, aufnehmen, imap_klasse=None):
    """Holt neue Mails ab.

    einstellung: dict mit host, port, benutzer, passwort, ordner, absender (Liste), uid, uidvalidity
    aufnehmen(dateiname, inhalt, herkunft) -> Ergebnis-dict von pdf_aufnehmen
    Gibt (meldungen, neue_uid, uidvalidity) zurück; meldungen = [(ok, text)].
    """
    meldungen = []
    verbindung = (imap_klasse or imaplib.IMAP4_SSL)(einstellung["host"], int(einstellung.get("port") or 993), timeout=30)
    try:
        verbindung.login(einstellung["benutzer"], einstellung["passwort"])
        typ, daten = verbindung.select(einstellung.get("ordner") or "INBOX", readonly=True)
        if typ != "OK":
            raise RuntimeError(f"Ordner „{einstellung.get('ordner') or 'INBOX'}“ nicht gefunden")
        _typ, wert = verbindung.response("UIDVALIDITY")
        uidvalidity = (wert[0].decode() if wert and wert[0] else "")
        letzte = int(einstellung.get("uid") or 0)
        if uidvalidity and str(einstellung.get("uidvalidity") or "") not in ("", uidvalidity):
            letzte = 0          # Postfach wurde neu aufgebaut – von vorne zählen
        typ, daten = verbindung.uid("SEARCH", None, f"UID {letzte + 1}:*")
        uids = sorted(int(u) for u in (daten[0] or b"").split() if int(u) > letzte)
        hoechste = letzte
        for uid in uids:
            typ, teile = verbindung.uid("FETCH", str(uid), "(BODY.PEEK[])")
            roh = next((t[1] for t in teile if isinstance(t, tuple)), None)
            hoechste = max(hoechste, uid)
            if not roh:
                continue
            nachricht = email.message_from_bytes(roh, policy=policy.default)
            absender = parseaddr(nachricht.get("From", ""))[1]
            betreff = str(nachricht.get("Subject", "") or "(ohne Betreff)")
            if not absender_erlaubt(absender, einstellung.get("absender") or []):
                meldungen.append((False, f"Mail von {absender or 'unbekannt'} ignoriert (Absender nicht freigegeben): {betreff}"))
                continue
            anhaenge = pdf_anhaenge(nachricht)
            if not anhaenge:
                meldungen.append((False, f"Mail von {absender} ohne PDF-Anhang: {betreff}"))
                continue
            for name, inhalt in anhaenge:
                e = aufnehmen(name, inhalt, f"E-Mail von {absender}")
                if e.get("fehler"):
                    meldungen.append((False, e["fehler"]))
                else:
                    meldungen.append((True, f"{name}: {e['anzahl']} Stimme(n) – „{e['titel']}“ (von {absender})"))
        return meldungen, hoechste, uidvalidity
    finally:
        try:
            verbindung.logout()
        except Exception:
            pass


if __name__ == "__main__":
    import app

    with app.app.app_context():
        ergebnis = app.mail_abrufen()
    for ok, text in ergebnis:
        print(("OK   " if ok else "!!   ") + text)
    if not ergebnis:
        print("Keine neuen Scans.")
