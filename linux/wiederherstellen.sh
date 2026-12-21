#!/usr/bin/env bash
# Daten aus einer Sicherung (oder aus daten.zip von PythonAnywhere) zurückholen.
#
#   bash linux/wiederherstellen.sh ~/notenarchiv-sicherungen/notenarchiv-2027-01-05-0300.tar.gz
#   bash linux/wiederherstellen.sh ~/daten.zip
#
# Die aktuellen Daten werden vorher nach daten.vorher-<Zeit> verschoben, gehen also nicht verloren.
set -euo pipefail

ORDNER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATEN="${NOTENARCHIV_DATEN:-$ORDNER/daten}"
QUELLE="${1:-}"

if [ -z "$QUELLE" ] || [ ! -f "$QUELLE" ]; then
  echo "Aufruf: bash linux/wiederherstellen.sh <sicherung.tar.gz | daten.zip>"
  exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
case "$QUELLE" in
  *.zip)    python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$QUELLE" "$TMP" ;;
  *.tar.gz) tar -xzf "$QUELLE" -C "$TMP" ;;
  *)        echo "Unbekanntes Format (erwartet .tar.gz oder .zip)"; exit 1 ;;
esac
# daten.zip von PythonAnywhere enthält einen Ordner "daten/"
NEU="$TMP"; [ -f "$TMP/daten/noten.db" ] && NEU="$TMP/daten"
if [ ! -f "$NEU/noten.db" ]; then
  echo "In der Datei ist keine noten.db – ist das die richtige Sicherung?"
  exit 1
fi

echo "==> Notenarchiv anhalten"
sudo systemctl stop notenarchiv 2>/dev/null || true
if [ -d "$DATEN" ]; then
  VORHER="$DATEN.vorher-$(date +%Y%m%d-%H%M%S)"
  mv "$DATEN" "$VORHER"
  echo "    bisherige Daten liegen jetzt in $VORHER"
fi
mkdir -p "$DATEN"
cp -a "$NEU"/. "$DATEN"/
echo "==> Notenarchiv starten"
sudo systemctl start notenarchiv 2>/dev/null || true
echo "Fertig – $(ls "$DATEN/pdfs" 2>/dev/null | wc -l) PDF-Dateien wiederhergestellt."
