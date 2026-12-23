"""Zustand des Servers für die Admin-Seite „Server“: nur lesen, nichts steuern.

Jede Prüfung liefert ein dict mit name, wert, ampel (gruen | gelb | rot | grau) und hinweis.
Was es auf einem System nicht gibt (z.B. /proc unter Windows), wird grau oder ausgelassen –
nie ein Fehler. Werte, die Root-Rechte brauchen (Festplatten-Gesundheit), liest die App aus
/var/lib/notenarchiv/festplatte.json; die Datei schreibt linux/festplatte_pruefen.py täglich als root.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime

START = time.time()
FESTPLATTE_JSON = os.environ.get("NOTENARCHIV_FESTPLATTE", "/var/lib/notenarchiv/festplatte.json")
SICHERUNG_ORDNER = os.environ.get("SICHERUNG_ZIEL", os.path.expanduser("~/notenarchiv-sicherungen"))
RANG = {"grau": 0, "gruen": 1, "gelb": 2, "rot": 3}

_cache = {}
_sperre = threading.Lock()


def zwischengespeichert(schluessel, sekunden, fn):
    with _sperre:
        eintrag = _cache.get(schluessel)
        if eintrag and time.time() - eintrag[0] < sekunden:
            return eintrag[1]
    wert = fn()
    with _sperre:
        _cache[schluessel] = (time.time(), wert)
    return wert


def groesse(b):
    for einheit in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or einheit == "TB":
            return f"{b:.0f} {einheit}" if einheit in ("B", "KB") else f"{b:.1f} {einheit}".replace(".", ",")
        b /= 1024


def dauer(sekunden):
    sekunden = int(sekunden)
    tage, rest = divmod(sekunden, 86400)
    stunden, rest = divmod(rest, 3600)
    if tage:
        return f"{tage} Tag{'e' if tage != 1 else ''}, {stunden} Std."
    if stunden:
        return f"{stunden} Std., {rest // 60} Min."
    return f"{max(1, rest // 60)} Min."


def zeitpunkt(ts):
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M")


def eintrag(name, wert, ampel="gruen", hinweis=""):
    return {"name": name, "wert": wert, "ampel": ampel, "hinweis": hinweis}


def ordner_groesse(pfad):
    gesamt = 0
    for wurzel, _ordner, dateien in os.walk(pfad):
        for d in dateien:
            try:
                gesamt += os.path.getsize(os.path.join(wurzel, d))
            except OSError:
                pass
    return gesamt


# --------------------------------------------------------------------------- einzelne Prüfungen

def speicherplatz(daten):
    u = shutil.disk_usage(daten)
    anteil = u.used / u.total * 100
    ampel = "rot" if anteil >= 90 or u.free < 1024 ** 3 else "gelb" if anteil >= 80 else "gruen"
    hinweis = {"rot": "Fast voll – neue Noten und Sicherungen können scheitern. Alte Sicherungen auf einen "
                      "anderen Datenträger verschieben oder eine größere Festplatte einbauen.",
               "gelb": "Wird knapp – demnächst aufräumen."}.get(ampel, "")
    return eintrag("Speicherplatz", f"{anteil:.0f} % belegt · {groesse(u.free)} frei von {groesse(u.total)}",
                   ampel, hinweis)


def arbeitsspeicher():
    gesamt = frei = None
    if os.path.exists("/proc/meminfo"):
        werte = {}
        with open("/proc/meminfo") as f:
            for zeile in f:
                k, v = zeile.split(":", 1)
                werte[k] = int(v.split()[0]) * 1024
        gesamt, frei = werte.get("MemTotal"), werte.get("MemAvailable")
    elif sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        s = Status(); s.dwLength = ctypes.sizeof(Status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            gesamt, frei = s.ullTotalPhys, s.ullAvailPhys
    if not gesamt or frei is None:
        return None
    anteil = frei / gesamt * 100
    ampel = "rot" if anteil < 5 else "gelb" if anteil < 15 else "gruen"
    return eintrag("Arbeitsspeicher", f"{groesse(frei)} verfügbar von {groesse(gesamt)}", ampel,
                   "Kurzzeitig wenig ist normal, während die Notenerkennung läuft." if ampel != "gruen" else "")


def prozessorlast():
    if not hasattr(os, "getloadavg"):
        return None
    try:
        last1, _last5, last15 = os.getloadavg()
    except OSError:
        return None
    kerne = os.cpu_count() or 1
    ampel = "rot" if last15 > 2 * kerne else "gelb" if last15 > kerne else "gruen"
    return eintrag("Prozessorlast", f"{last1:.1f}".replace(".", ",") + " (letzte Minute) · " + f"{last15:.1f}".replace(".", ",")
                   + f" (15 Min.) bei {kerne} Kern(en)",
                   ampel, "Dauerhaft hoch – läuft etwas Ungewöhnliches?" if ampel != "gruen" else "")


def temperatur():
    werte = []
    for pfad in glob.glob("/sys/class/thermal/thermal_zone*/temp") + glob.glob("/sys/class/hwmon/hwmon*/temp*_input"):
        try:
            with open(pfad) as f:
                t = int(f.read().strip()) / 1000
            if 0 < t < 150:
                werte.append(t)
        except (OSError, ValueError):
            pass
    if not werte:
        return None
    t = max(werte)
    ampel = "rot" if t >= 90 else "gelb" if t >= 80 else "gruen"
    return eintrag("Temperatur (Prozessor)", f"{t:.0f} °C", ampel,
                   "Zu heiß – Lüfter und Staub prüfen, nicht in einen Schrank stellen." if ampel != "gruen" else "")


def laufzeit():
    teile = [f"App seit {dauer(time.time() - START)}"]
    try:
        with open("/proc/uptime") as f:
            teile.insert(0, f"Server seit {dauer(float(f.read().split()[0]))}")
    except OSError:
        pass
    return eintrag("Laufzeit", " · ".join(teile), "gruen")


def sicherung(daten):
    """Letzte Sicherung: sichern.sh schreibt daten/sicherung.json; sonst den Sicherungsordner ansehen."""
    info = None
    try:
        with open(os.path.join(daten, "sicherung.json"), encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        pass
    if info and info.get("art") == "restic":
        return _restic_sicherung(info)
    ordner = (info or {}).get("ziel") or SICHERUNG_ORDNER
    dateien = sorted(glob.glob(os.path.join(ordner, "notenarchiv-*.tar.gz")), key=os.path.getmtime)
    if not dateien:
        return eintrag("Letzte Sicherung", "keine gefunden", "gelb",
                       "Es gibt keine automatische Sicherung. Auf dem Linux-Server richtet installieren.sh sie ein "
                       "(täglich 03:00); sonst regelmäßig den Ordner „daten“ kopieren.")
    letzte = dateien[-1]
    alter = time.time() - os.path.getmtime(letzte)
    ampel = "rot" if alter > 4 * 86400 else "gelb" if alter > 36 * 3600 else "gruen"
    hinweis = "" if ampel == "gruen" else (
        "Die tägliche Sicherung läuft nicht mehr. Prüfen mit:  systemctl status notenarchiv-sicherung  "
        "(oft ist die Festplatte voll).")
    gesamt = sum(os.path.getsize(d) for d in dateien)
    return eintrag("Letzte Sicherung",
                   f"vor {dauer(alter)} ({zeitpunkt(os.path.getmtime(letzte))}) · {groesse(os.path.getsize(letzte))} · "
                   f"{len(dateien)} Sicherung(en), zusammen {groesse(gesamt)}", ampel,
                   hinweis or "Tipp: Einmal im Monat die neueste Sicherung auf einen anderen Datenträger kopieren.")


def _restic_sicherung(info):
    """Sicherung mit restic (nur Änderungen): Zeit, Zahl der Stände und Platz stehen in sicherung.json."""
    try:
        zeit = float(info.get("zeit") or 0)
    except (TypeError, ValueError):
        zeit = 0
    alter = time.time() - zeit
    ampel = "rot" if alter > 4 * 86400 else "gelb" if alter > 36 * 3600 else "gruen"
    hinweis = "" if ampel == "gruen" else (
        "Die tägliche Sicherung läuft nicht mehr. Prüfen mit:  systemctl status notenarchiv-sicherung  "
        "(oft ist die Festplatte voll).")
    text = f"vor {dauer(alter)} ({zeitpunkt(zeit)}) · {info.get('staende', '?')} Stände"
    if isinstance(info.get("groesse"), int):
        text += f", zusammen {groesse(info['groesse'])}"
    pruef = info.get("pruefung_zeit")
    if isinstance(pruef, (int, float)):
        if info.get("pruefung_ok") is False:
            ampel = "rot"
            hinweis = ("Die Probe-Prüfung der Sicherung hat Fehler gefunden. Am Server erneut prüfen und "
                       "Meldung ansehen:  SICHERUNG_PRUEFEN=1 bash ~/notenarchiv/linux/sichern.sh")
        else:
            text += f" · geprüft {zeitpunkt(pruef)}"
    return eintrag("Letzte Sicherung", text, ampel, hinweis or
                   "Gespeichert wird nur, was sich geändert hat – verschlüsselt. Passwort gut aufbewahren:  "
                   "cat ~/.config/notenarchiv/sicherung-passwort")


def festplatte():
    try:
        with open(FESTPLATTE_JSON, encoding="utf-8") as f:
            info = json.load(f)
    except FileNotFoundError:
        if not sys.platform.startswith("linux"):
            return None
        return eintrag("Festplatte (Gesundheit)", "nicht eingerichtet", "grau",
                       "Einmalig am Server:  bash ~/notenarchiv/linux/festplatte_einrichten.sh")
    except (OSError, ValueError):
        return eintrag("Festplatte (Gesundheit)", "Prüfdatei nicht lesbar", "gelb")
    platten = info.get("platten", [])
    if not platten:
        return eintrag("Festplatte (Gesundheit)", info.get("fehler") or "keine Festplatte erkannt", "grau",
                       "Manche Festplatten (z.B. in USB-Gehäusen oder virtuellen Maschinen) melden keine Werte.")
    alter = time.time() - info.get("zeit", 0)
    texte, ampel = [], "gruen"
    for p in platten:
        teil = f"{p.get('modell') or p.get('geraet')}: " + ("in Ordnung" if p.get("ok") else
                                                              "FEHLER" if p.get("ok") is False else "unbekannt")
        if p.get("temperatur"):
            teil += f", {p['temperatur']} °C"
        if p.get("stunden"):
            teil += ", " + f"{p['stunden']:,}".replace(",", ".") + " Betriebsstunden"
        if p.get("defekte_sektoren"):
            teil += f", {p['defekte_sektoren']} umgelagerte/defekte Sektoren"
            ampel = max(ampel, "gelb", key=RANG.get)
        if p.get("ok") is False:
            ampel = "rot"
        texte.append(teil)
    hinweis = {"rot": "Die Festplatte meldet einen Fehler: sofort eine Sicherung auf einen anderen Datenträger "
                      "kopieren und die Platte tauschen.",
               "gelb": "Erste Verschleißzeichen – Sicherungen besonders im Blick behalten."}.get(ampel, "")
    if alter > 3 * 86400:
        ampel = max(ampel, "gelb", key=RANG.get)
        hinweis = (hinweis + " " if hinweis else "") + f"Letzte Prüfung vor {dauer(alter)} – läuft der Prüf-Timer?"
    return eintrag("Festplatte (Gesundheit)", " · ".join(texte), ampel, hinweis)


def systempflege():
    """Neustart nötig? Offene Updates? (Ubuntu; Sicherheitsupdates installiert unattended-upgrades selbst)"""
    if not os.path.exists("/usr/bin/apt-get"):
        return None
    teile, ampel, hinweis = [], "gruen", ""
    if os.path.exists("/var/run/reboot-required"):
        ampel = "gelb"
        teile.append("Neustart nötig")
        hinweis = ("Ein Update braucht einen Neustart. Zu einer ruhigen Zeit (nicht vor einem Auftritt):  sudo reboot  "
                   "– das Notenarchiv startet von selbst wieder.")

    def updates():
        try:
            r = subprocess.run(["/usr/lib/update-notifier/apt-check"], capture_output=True, text=True, timeout=60)
            alle, sicherheit = (int(x) for x in r.stderr.strip().split(";")[:2])
            return alle, sicherheit
        except Exception:
            return None
    u = zwischengespeichert("updates", 3600, updates)
    if u:
        teile.append(f"{u[0]} Update(s) verfügbar, davon {u[1]} Sicherheitsupdate(s)" if u[0] else "alles aktuell")
        if u[1] and ampel == "gruen":
            hinweis = "Sicherheitsupdates installiert der Server nachts selbst (unattended-upgrades)."
    return eintrag("Systempflege", " · ".join(teile) or "kein Neustart nötig", ampel, hinweis)


def version(basis):
    def holen():
        try:
            r = subprocess.run(["git", "-C", basis, "log", "-1", "--format=%h vom %cd", "--date=format:%d.%m.%Y"],
                               capture_output=True, text=True, timeout=10)
            return r.stdout.strip() or None
        except Exception:
            return None
    v = zwischengespeichert("version", 600, holen)
    return eintrag("Programmversion", v, "gruen", "Aktualisieren am Server:  ~/notenarchiv/linux/aktualisieren.sh") \
        if v else None


def ergebnis(pruefungen):
    liste = [p for p in pruefungen if p]
    schlimmste = max((p["ampel"] for p in liste), key=RANG.get, default="grau")
    return liste, schlimmste


def system_pruefen(daten, basis):
    """Alle Prüfungen zum System (ohne Datenbank)."""
    return [speicherplatz(daten), sicherung(daten), festplatte(), arbeitsspeicher(), prozessorlast(),
            temperatur(), systempflege(), laufzeit(), version(basis)]
