#!/usr/bin/env bash
# Neueste Version von GitHub holen und das Notenarchiv neu starten.
#
#   bash linux/aktualisieren.sh
set -euo pipefail

ORDNER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ORDNER"

echo "==> Sicherung vor dem Update"
bash linux/sichern.sh

echo "==> Neue Version holen"
git pull --ff-only

echo "==> Python-Pakete aktualisieren"
.venv/bin/pip install -q -r requirements.txt

echo "==> Neu starten"
sudo systemctl restart notenarchiv
sleep 3
if systemctl is-active -q notenarchiv; then
  echo "Fertig – Version $(git log -1 --format='%h vom %cd' --date=format:'%d.%m.%Y') läuft."
else
  echo "Der Dienst ist nicht gestartet. Fehler anzeigen mit:  journalctl -u notenarchiv -n 50"
  exit 1
fi
