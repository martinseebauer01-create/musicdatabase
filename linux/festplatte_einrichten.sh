#!/usr/bin/env bash
# Tägliche Prüfung der Festplatten-Gesundheit (SMART) einrichten – für die Seite „Server“ im Notenarchiv.
#
#   bash linux/festplatte_einrichten.sh
#
# Kann beliebig oft ausgeführt werden. Das Prüfprogramm wird nach /usr/local/sbin kopiert und gehört root;
# so kann es auch jemand, der die App übernimmt, nicht verändern.
set -euo pipefail
ORDNER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Hängt noch eine halb eingerichtete Installation (z.B. Audiveris ohne Startmenü-Ordner), zuerst abschließen –
# sonst scheitert jede weitere Paketinstallation mit "dpkg returned an error code (1)".
if sudo dpkg --audit | grep -q .; then
  echo "==> Unvollständige Paketinstallation abschließen"
  sudo mkdir -p /usr/share/applications /usr/share/desktop-directories
  sudo dpkg --configure -a || echo "   Konnte nicht abgeschlossen werden – Ausgabe von  sudo dpkg --configure -a  prüfen."
fi
if ! command -v smartctl >/dev/null; then
  echo "==> smartmontools installieren"
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends smartmontools >/dev/null
fi
sudo install -o root -g root -m 755 "$ORDNER/linux/festplatte_pruefen.py" /usr/local/sbin/notenarchiv-festplatte
sudo tee /etc/systemd/system/notenarchiv-festplatte.service >/dev/null <<'UNIT'
[Unit]
Description=Notenarchiv: Festplatten-Gesundheit prüfen

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/notenarchiv-festplatte
UNIT
sudo tee /etc/systemd/system/notenarchiv-festplatte.timer >/dev/null <<'UNIT'
[Unit]
Description=Notenarchiv: Festplatten täglich prüfen

[Timer]
OnCalendar=*-*-* 04:00
OnBootSec=10min
Persistent=true

[Install]
WantedBy=timers.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable -q --now notenarchiv-festplatte.timer
echo "==> Festplatten jetzt prüfen"
sudo systemctl start notenarchiv-festplatte.service
sudo journalctl -u notenarchiv-festplatte -n 5 --no-pager -o cat | grep -v "^notenarchiv-festplatte" || true
echo "Fertig – das Ergebnis steht im Notenarchiv unter „Server“."
