#!/usr/bin/env bash
# Daten aus einer Sicherung (oder aus daten.zip von PythonAnywhere) zurückholen.
#
#   bash linux/wiederherstellen.sh                  zeigt die vorhandenen Sicherungsstände
#   bash linux/wiederherstellen.sh latest           neuester Stand der restic-Sicherung
#   bash linux/wiederherstellen.sh 3f9a1c2e         ein bestimmter Stand (ID aus der Liste)
#   bash linux/wiederherstellen.sh ~/notenarchiv-sicherungen/notenarchiv-2027-01-05-0300.tar.gz
#   bash linux/wiederherstellen.sh ~/daten.zip
#
# Die aktuellen Daten werden vorher nach daten.vorher-<Zeit> verschoben, gehen also nicht verloren.
set -euo pipefail

ORDNER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$ORDNER/linux/_sicherung.sh"
QUELLE="${1:-}"

restic_bereit() { command -v restic >/dev/null && [ -f "$RESTIC_REPOSITORY/config" ]; }

if [ -z "$QUELLE" ]; then
  if restic_bereit; then
    echo "Sicherungsstände in $RESTIC_REPOSITORY:"
    restic snapshots --tag notenarchiv --compact
  fi
  ls -1t "$ZIEL"/notenarchiv-*.tar.gz 2>/dev/null | sed 's/^/  ältere Sicherung: /' || true
  echo
  echo "Aufruf: bash linux/wiederherstellen.sh <latest | Stand-ID | sicherung.tar.gz | daten.zip>"
  exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if [ -f "$QUELLE" ]; then
  case "$QUELLE" in
    *.zip)    python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$QUELLE" "$TMP" ;;
    *.tar.gz) tar -xzf "$QUELLE" -C "$TMP" ;;
    *)        echo "Unbekanntes Format (erwartet .tar.gz oder .zip)"; exit 1 ;;
  esac
  # daten.zip von PythonAnywhere enthält einen Ordner "daten/"
  NEU="$TMP"; [ -f "$TMP/daten/noten.db" ] && NEU="$TMP/daten"
elif [[ "$QUELLE" =~ ^(latest|[0-9a-f]{8,64})$ ]]; then
  if ! restic_bereit; then
    echo "Keine restic-Sicherung gefunden ($RESTIC_REPOSITORY) oder restic nicht installiert."
    exit 1
  fi
  echo "==> Stand $QUELLE auspacken"
  restic restore "$QUELLE" --tag notenarchiv --target "$TMP" --quiet
  # restic legt die Dateien unter ihrem ursprünglichen Pfad ab – den Datenordner darin suchen
  DB="$(find "$TMP" -path "*/$DB_KOPIE_ORDNER/$DB_KOPIE_NAME" -print -quit)"
  if [ -z "$DB" ]; then
    echo "In diesem Stand ist keine Datenbank – ist das die richtige Sicherung?"
    exit 1
  fi
  NEU="$(dirname "$(dirname "$DB")")"
  mv "$DB" "$NEU/noten.db"
  rmdir "$NEU/$DB_KOPIE_ORDNER" 2>/dev/null || true
else
  echo "„$QUELLE“ ist weder eine Datei noch ein Sicherungsstand. Liste anzeigen:  bash linux/wiederherstellen.sh"
  exit 1
fi

if [ ! -f "$NEU/noten.db" ]; then
  echo "In der Sicherung ist keine noten.db – ist das die richtige Sicherung?"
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
