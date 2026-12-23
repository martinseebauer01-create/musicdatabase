#!/usr/bin/env bash
# Notenarchiv sichern: Datenbank (im laufenden Betrieb konsistent), PDFs, MusicXML und Schlüssel
# in eine Datei  ~/notenarchiv-sicherungen/notenarchiv-JJJJ-MM-TT-HHMM.tar.gz
#
#   bash linux/sichern.sh
#
# Läuft nach der Installation täglich automatisch. Einstellbar über Umgebungsvariablen:
#   SICHERUNG_ZIEL      Zielordner, z.B. eine externe Platte  (Standard ~/notenarchiv-sicherungen)
#   SICHERUNG_BEHALTEN  wie viele Sicherungen bleiben         (Standard 14)
set -euo pipefail

ORDNER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATEN="${NOTENARCHIV_DATEN:-$ORDNER/daten}"
ZIEL="${SICHERUNG_ZIEL:-$HOME/notenarchiv-sicherungen}"
BEHALTEN="${SICHERUNG_BEHALTEN:-14}"

if [ ! -f "$DATEN/noten.db" ]; then
  echo "Keine Datenbank in $DATEN gefunden – nichts zu sichern."
  exit 1
fi

mkdir -p "$ZIEL"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# SQLite-Sicherung über die Backup-Funktion: auch während der Server schreibt konsistent
python3 - "$DATEN/noten.db" "$TMP/noten.db" <<'EOF'
import sqlite3, sys
quelle, ziel = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
with ziel:
    quelle.backup(ziel)
ziel.close(); quelle.close()
EOF
[ -d "$DATEN/pdfs" ] && cp -a "$DATEN/pdfs" "$TMP/"
[ -d "$DATEN/musicxml" ] && cp -a "$DATEN/musicxml" "$TMP/"
[ -f "$DATEN/secret.key" ] && cp -a "$DATEN/secret.key" "$TMP/"

DATEI="$ZIEL/notenarchiv-$(date +%Y-%m-%d-%H%M).tar.gz"
tar -czf "$DATEI" -C "$TMP" .
chmod 600 "$DATEI"
echo "Gesichert: $DATEI ($(du -h "$DATEI" | cut -f1))"
# für die Seite „Server“: wann und wohin zuletzt gesichert wurde
python3 - "$DATEN/sicherung.json" "$DATEI" "$ZIEL" <<'EOF'
import json, os, sys, time
with open(sys.argv[1], "w") as f:
    json.dump({"zeit": time.time(), "datei": os.path.basename(sys.argv[2]), "ziel": sys.argv[3]}, f)
EOF

# alte Sicherungen aufräumen
ls -1t "$ZIEL"/notenarchiv-*.tar.gz 2>/dev/null | tail -n +"$((BEHALTEN + 1))" | while read -r alt; do
  rm -f -- "$alt"
done
