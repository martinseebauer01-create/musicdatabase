#!/usr/bin/python3
"""Festplatten-Gesundheit (SMART) prüfen und für das Notenarchiv ablegen.

Läuft täglich als root (smartctl braucht das) über den Timer notenarchiv-festplatte.timer.
Installiert als /usr/local/sbin/notenarchiv-festplatte (gehört root – die App kann es nicht ändern).
Schreibt nur  /var/lib/notenarchiv/festplatte.json  (für alle lesbar, ohne persönliche Daten).
"""
import json
import os
import subprocess
import tempfile
import time

AUS = "/var/lib/notenarchiv/festplatte.json"


def smartctl(*args):
    r = subprocess.run(["smartctl", "-j", *args], capture_output=True, text=True, timeout=180)
    try:
        return json.loads(r.stdout or "{}")
    except ValueError:
        return {}


def main():
    ergebnis = {"zeit": time.time(), "platten": []}
    try:
        for d in smartctl("--scan").get("devices", []):
            info = smartctl("-H", "-A", "-i", "-d", d.get("type", "auto"), d["name"])
            if not info.get("smart_status") and not info.get("model_name"):
                continue                                     # z.B. USB-Gehäuse ohne SMART
            defekt = 0
            for a in info.get("ata_smart_attributes", {}).get("table", []):
                if a.get("id") in (5, 197, 198):             # umgelagerte / ausstehende / unkorrigierbare Sektoren
                    defekt += int(a.get("raw", {}).get("value", 0) or 0)
            nvme = info.get("nvme_smart_health_information_log", {})
            defekt += int(nvme.get("media_errors", 0) or 0)
            ergebnis["platten"].append({
                "geraet": d["name"],
                "modell": info.get("model_name") or info.get("model_family") or "",
                "ok": info.get("smart_status", {}).get("passed"),
                "temperatur": info.get("temperature", {}).get("current"),
                "stunden": info.get("power_on_time", {}).get("hours"),
                "defekte_sektoren": defekt,
            })
    except FileNotFoundError:
        ergebnis["fehler"] = "smartctl ist nicht installiert (Paket smartmontools)"
    except Exception as e:                                   # nie abbrechen – Fehler in die Datei schreiben
        ergebnis["fehler"] = f"Prüfung fehlgeschlagen: {e}"
    os.makedirs(os.path.dirname(AUS), mode=0o755, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(AUS))
    with os.fdopen(fd, "w") as f:
        json.dump(ergebnis, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, AUS)
    for p in ergebnis["platten"]:
        print(f"{p['geraet']} {p['modell']}: {'in Ordnung' if p['ok'] else 'FEHLER' if p['ok'] is False else 'unbekannt'}")
    if ergebnis.get("fehler"):
        print(ergebnis["fehler"])


if __name__ == "__main__":
    main()
