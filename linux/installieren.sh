#!/usr/bin/env bash
# Notenarchiv auf Ubuntu oder Debian installieren und als Dienst einrichten.
#
#   bash linux/installieren.sh
#
# Als normaler Benutzer starten (nicht als root); für Systemänderungen wird nach dem
# sudo-Passwort gefragt. Kann gefahrlos mehrmals ausgeführt werden.
# Danach startet das Notenarchiv automatisch beim Hochfahren und nach einem Absturz neu.
set -euo pipefail

ORDNER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BENUTZER="$(id -un)"
PORT="${PORT:-5000}"
DIENST=/etc/systemd/system/notenarchiv.service

schritt() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }

if [ "$(id -u)" -eq 0 ]; then
  echo "Bitte als normaler Benutzer starten (ohne sudo):  bash linux/installieren.sh"
  exit 1
fi
if ! command -v apt-get >/dev/null; then
  echo "Dieses Skript ist für Ubuntu/Debian (apt). Andere Systeme: siehe README."
  exit 1
fi

schritt "Programme installieren (Python, Texterkennung Deutsch, Git)"
sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q \
  python3 python3-venv python3-pip tesseract-ocr tesseract-ocr-deu git unattended-upgrades

schritt "Automatische Sicherheitsupdates einschalten"
sudo tee /etc/apt/apt.conf.d/20auto-upgrades >/dev/null <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

schritt "Python-Umgebung einrichten"
cd "$ORDNER"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
mkdir -p daten

schritt "Dienst einrichten (Start beim Hochfahren, Neustart nach Fehlern)"
sudo tee "$DIENST" >/dev/null <<EOF
[Unit]
Description=Notenarchiv
After=network-online.target
Wants=network-online.target

[Service]
User=$BENUTZER
WorkingDirectory=$ORDNER
Environment=PORT=$PORT HOST=0.0.0.0 PYTHONUNBUFFERED=1
ExecStart=$ORDNER/.venv/bin/python server.py
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full

[Install]
WantedBy=multi-user.target
EOF

schritt "Tägliche Sicherung einrichten (03:00 Uhr, die letzten 14 bleiben)"
sudo tee /etc/systemd/system/notenarchiv-sicherung.service >/dev/null <<EOF
[Unit]
Description=Notenarchiv sichern

[Service]
Type=oneshot
User=$BENUTZER
ExecStart=/usr/bin/env bash $ORDNER/linux/sichern.sh
EOF
sudo tee /etc/systemd/system/notenarchiv-sicherung.timer >/dev/null <<'EOF'
[Unit]
Description=Notenarchiv täglich sichern

[Timer]
OnCalendar=*-*-* 03:00
Persistent=true

[Install]
WantedBy=timers.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable -q notenarchiv notenarchiv-sicherung.timer
sudo systemctl restart notenarchiv
sudo systemctl start notenarchiv-sicherung.timer

if command -v ufw >/dev/null && sudo ufw status | grep -q "Status: active"; then
  schritt "Firewall: Port $PORT freigeben"
  sudo ufw allow "$PORT/tcp" >/dev/null
fi

sleep 3
if systemctl is-active -q notenarchiv; then
  schritt "Fertig – das Notenarchiv läuft"
  for ip in $(hostname -I); do
    case "$ip" in *:*) ;; *) echo "   http://$ip:$PORT" ;; esac
  done
  echo "   http://$(hostname).local:$PORT   (falls euer Netzwerk Namen auflöst)"
  echo
  echo "Beim ersten Aufruf legst du den Administrator an."
  echo "Status: systemctl status notenarchiv     Protokoll: journalctl -u notenarchiv -f"
else
  echo "Der Dienst ist nicht gestartet. Fehler anzeigen mit:  journalctl -u notenarchiv -n 50"
  exit 1
fi
