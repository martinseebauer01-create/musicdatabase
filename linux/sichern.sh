#!/usr/bin/env bash
# Notenarchiv sichern: Datenbank (im laufenden Betrieb konsistent), PDFs, MusicXML und Schlüssel.
#
#   bash linux/sichern.sh
#
# Läuft nach der Installation täglich um 03:00 automatisch.
#
# Mit restic (am Linux-Server Standard): Jede Sicherung speichert nur, was sich geändert hat – verschlüsselt.
#   So bleiben viele Stände und brauchen zusammen kaum mehr Platz als eine einzige Kopie:
#   die letzten 14 Tage, 8 Wochen und 12 Monate (einstellbar, siehe unten). Sonntags wird zusätzlich
#   ein Teil der Sicherung probehalber gelesen, um Schäden früh zu bemerken.
#   Das Passwort steht in ~/.config/notenarchiv/sicherung-passwort – OHNE ES LASSEN SICH DIE
#   SICHERUNGEN NICHT ÖFFNEN. Bitte einmal anzeigen und außerhalb des Servers aufbewahren:
#       cat ~/.config/notenarchiv/sicherung-passwort
#
# Ohne restic (z.B. unter Windows/Git Bash): wie früher je Sicherung eine Datei
#   ~/notenarchiv-sicherungen/notenarchiv-JJJJ-MM-TT-HHMM.tar.gz, die letzten SICHERUNG_BEHALTEN bleiben.
#
# Einstellbar über Umgebungsvariablen (siehe auch linux/_sicherung.sh):
#   SICHERUNG_TAGE / SICHERUNG_WOCHEN / SICHERUNG_MONATE   (Standard 14 / 8 / 12, nur restic)
#   SICHERUNG_BEHALTEN                                     (Standard 14, nur tar)
set -euo pipefail

ORDNER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$ORDNER/linux/_sicherung.sh"

if [ ! -f "$DATEN/noten.db" ]; then
  echo "Keine Datenbank in $DATEN gefunden – nichts zu sichern."
  exit 1
fi
mkdir -p "$ZIEL"

# Ergebnis für die Seite „Server“ im Notenarchiv (Werte als JSON, bisherige Prüfwerte bleiben erhalten)
status_schreiben() {
  python3 - "$DATEN/sicherung.json" "$@" <<'EOF'
import json, sys, time
pfad, werte = sys.argv[1], dict(a.split("=", 1) for a in sys.argv[2:])
try:
    alt = json.load(open(pfad))
except Exception:
    alt = {}
neu = {k: v for k, v in alt.items() if k.startswith("pruefung")}
for k, v in werte.items():
    neu[k] = int(v) if v.isdigit() else (v == "ja") if v in ("ja", "nein") else v
neu["zeit"] = time.time()
with open(pfad, "w") as f:
    json.dump(neu, f)
EOF
}

if [ "$SICHERUNG_ART" = "tar" ]; then
  # ---------------------------------------------------------------- einfache Variante: tar.gz
  BEHALTEN="${SICHERUNG_BEHALTEN:-14}"
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  db_kopieren "$TMP/noten.db"
  [ -d "$DATEN/pdfs" ] && cp -a "$DATEN/pdfs" "$TMP/"
  [ -d "$DATEN/musicxml" ] && cp -a "$DATEN/musicxml" "$TMP/"
  [ -f "$DATEN/secret.key" ] && cp -a "$DATEN/secret.key" "$TMP/"
  DATEI="$ZIEL/notenarchiv-$(date +%Y-%m-%d-%H%M).tar.gz"
  tar -czf "$DATEI" -C "$TMP" .
  chmod 600 "$DATEI"
  echo "Gesichert: $DATEI ($(du -h "$DATEI" | cut -f1))"
  ls -1t "$ZIEL"/notenarchiv-*.tar.gz 2>/dev/null | tail -n +"$((BEHALTEN + 1))" | while read -r alt; do
    rm -f -- "$alt"
  done
  status_schreiben art=tar "ziel=$ZIEL" "datei=$(basename "$DATEI")"
  exit 0
fi

# ---------------------------------------------------------------- restic: nur Änderungen, verschlüsselt
if [ ! -f "$RESTIC_REPOSITORY/config" ]; then
  if [ ! -s "$RESTIC_PASSWORD_FILE" ]; then
    mkdir -p "$(dirname "$RESTIC_PASSWORD_FILE")"
    chmod 700 "$(dirname "$RESTIC_PASSWORD_FILE")"
    ( umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(24))' > "$RESTIC_PASSWORD_FILE" )
    echo "Neues Passwort für die Sicherung erzeugt: $RESTIC_PASSWORD_FILE"
    echo "WICHTIG: Ohne dieses Passwort lassen sich die Sicherungen nicht öffnen. Anzeigen und notieren mit:"
    echo "    cat $RESTIC_PASSWORD_FILE"
  fi
  echo "==> Sicherung anlegen: $RESTIC_REPOSITORY"
  restic init --quiet
fi
if [ ! -s "$RESTIC_PASSWORD_FILE" ]; then
  echo "Die Passwort-Datei $RESTIC_PASSWORD_FILE fehlt – ohne sie lässt sich die Sicherung nicht öffnen."
  echo "Wenn du das Passwort notiert hast: in diese Datei schreiben (chmod 600)."
  exit 1
fi

restic unlock --quiet 2>/dev/null || true          # Sperre eines abgebrochenen Laufs aufheben

KOPIE="$DATEN/$DB_KOPIE_ORDNER"
mkdir -p "$KOPIE"
rm -f "$KOPIE/$DB_KOPIE_NAME"
db_kopieren "$KOPIE/$DB_KOPIE_NAME"
trap 'rm -f "$KOPIE/$DB_KOPIE_NAME"' EXIT

echo "==> Sichern"
restic backup --quiet --tag notenarchiv --host notenarchiv \
  --exclude noten.db --exclude noten.db-wal --exclude noten.db-shm --exclude noten.db-journal \
  --exclude 'server.log*' --exclude sicherung.json \
  "$DATEN"

echo "==> Alte Stände aufräumen (behalten: ${SICHERUNG_TAGE:-14} Tage, ${SICHERUNG_WOCHEN:-8} Wochen, ${SICHERUNG_MONATE:-12} Monate)"
restic forget --quiet --tag notenarchiv --prune \
  --keep-daily "${SICHERUNG_TAGE:-14}" --keep-weekly "${SICHERUNG_WOCHEN:-8}" --keep-monthly "${SICHERUNG_MONATE:-12}"

PRUEFUNG=()
if [ "$(date +%u)" = "7" ] || [ -n "${SICHERUNG_PRUEFEN:-}" ]; then
  echo "==> Sicherung prüfen (ein Zwanzigstel der Daten wird probehalber gelesen)"
  if restic check --quiet --read-data-subset=1/20 >/dev/null; then
    PRUEFUNG=(pruefung_zeit="$(date +%s)" pruefung_ok=ja)
  else
    PRUEFUNG=(pruefung_zeit="$(date +%s)" pruefung_ok=nein)
    echo "ACHTUNG: Die Prüfung der Sicherung hat Fehler gefunden:  restic check"
  fi
fi

STAENDE="$(restic snapshots --json --tag notenarchiv | python3 -c 'import json, sys; print(len(json.load(sys.stdin)))')"
GROESSE="$(du -sb "$RESTIC_REPOSITORY" | cut -f1)"
status_schreiben art=restic "ziel=$RESTIC_REPOSITORY" "staende=$STAENDE" "groesse=$GROESSE" ${PRUEFUNG[@]+"${PRUEFUNG[@]}"}
echo "Gesichert – Stände: $STAENDE, in $RESTIC_REPOSITORY ($(du -sh "$RESTIC_REPOSITORY" | cut -f1) insgesamt)"

# Sicherungen aus der Zeit vor restic (tar.gz) nach 30 Tagen entfernen – die restic-Stände ersetzen sie
find "$ZIEL" -maxdepth 1 -name 'notenarchiv-*.tar.gz' -mtime +30 -delete 2>/dev/null || true
