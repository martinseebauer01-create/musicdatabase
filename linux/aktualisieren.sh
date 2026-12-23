#!/usr/bin/env bash
# Neueste Version von GitHub holen und das Notenarchiv neu starten.
#
#   bash linux/aktualisieren.sh
set -euo pipefail

ORDNER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ORDNER"

if [ "${1:-}" != "--weiter" ]; then
  echo "==> Sicherung vor dem Update"
  bash linux/sichern.sh

  echo "==> Neue Version holen"
  git pull --ff-only
  # die eben geholte Fassung dieses Skripts weitermachen lassen (falls neue Schritte dazugekommen sind)
  exec bash linux/aktualisieren.sh --weiter
fi

echo "==> Python-Pakete aktualisieren"
.venv/bin/pip install -q -r requirements.txt

if ! command -v restic >/dev/null; then
  echo "==> Platzsparende Sicherung einrichten (einmalig: restic)"
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q restic >/dev/null
  bash linux/sichern.sh
  echo
  echo "   WICHTIG: Ohne das Sicherungs-Passwort lassen sich die Sicherungen nicht öffnen."
  echo "   Einmal anzeigen und z.B. im Passwort-Manager oder auf Papier aufbewahren:"
  echo "       cat ~/.config/notenarchiv/sicherung-passwort"
  echo
fi

if [ ! -x /usr/local/sbin/notenarchiv-festplatte ] && [ -z "${OHNE_FESTPLATTE:-}" ]; then
  echo "==> Festplatten-Prüfung einrichten (einmalig)"
  bash linux/festplatte_einrichten.sh || echo "   übersprungen – später:  bash linux/festplatte_einrichten.sh"
fi

# Audiveris braucht auf Servern ohne Desktop zusätzliche Bibliotheken (GTK 3)
bash linux/audiveris_bibliotheken.sh || true

echo "==> Neu starten"
sudo systemctl restart notenarchiv
sleep 3
if systemctl is-active -q notenarchiv; then
  echo "Fertig – Version $(git log -1 --format='%h vom %cd' --date=format:'%d.%m.%Y') läuft."
else
  echo "Der Dienst ist nicht gestartet. Fehler anzeigen mit:  journalctl -u notenarchiv -n 50"
  exit 1
fi
