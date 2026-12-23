# Gemeinsame Einstellungen für sichern.sh und wiederherstellen.sh (wird eingebunden, nicht direkt gestartet).
# Vorher muss ORDNER (der Programmordner) gesetzt sein.
#
# Umgebungsvariablen (alle optional):
#   NOTENARCHIV_DATEN          Datenordner                         (Standard <Programmordner>/daten)
#   SICHERUNG_ZIEL             Ordner für Sicherungen              (Standard ~/notenarchiv-sicherungen)
#   SICHERUNG_REPO             restic-Sicherung                    (Standard <SICHERUNG_ZIEL>/restic)
#   SICHERUNG_PASSWORT_DATEI   Passwort der restic-Sicherung       (Standard ~/.config/notenarchiv/sicherung-passwort)
#   SICHERUNG_ART              restic | tar  (Standard: restic, falls installiert)

DATEN="${NOTENARCHIV_DATEN:-$ORDNER/daten}"
ZIEL="${SICHERUNG_ZIEL:-$HOME/notenarchiv-sicherungen}"
export RESTIC_REPOSITORY="${SICHERUNG_REPO:-$ZIEL/restic}"
export RESTIC_PASSWORD_FILE="${SICHERUNG_PASSWORT_DATEI:-$HOME/.config/notenarchiv/sicherung-passwort}"

if [ -z "${SICHERUNG_ART:-}" ]; then
  if command -v restic >/dev/null; then SICHERUNG_ART=restic; else SICHERUNG_ART=tar; fi
fi

# Die Datenbank wird nicht direkt gesichert (sie kann sich währenddessen ändern), sondern eine
# konsistente Kopie unter diesem Namen in diesem Unterordner von DATEN.
DB_KOPIE_ORDNER=".sicherung"
DB_KOPIE_NAME="noten-sicherung.db"

db_kopieren() {   # $1 = Ziel-Datei
  python3 - "$DATEN/noten.db" "$1" <<'EOF'
import sqlite3, sys
quelle, ziel = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
with ziel:
    quelle.backup(ziel)
ziel.close(); quelle.close()
EOF
}
