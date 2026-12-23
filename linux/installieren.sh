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

schritt "Programme installieren (Python, Texterkennung Deutsch, Git, Sicherung)"
sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q \
  python3 python3-venv python3-pip tesseract-ocr tesseract-ocr-deu git restic unattended-upgrades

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

if [ "${OMR:-ja}" != "nein" ] && [ ! -x /opt/audiveris/bin/Audiveris ]; then
  schritt "Notenerkennung Audiveris installieren (PDF -> MusicXML)"
  # Überspringen mit:  OMR=nein bash linux/installieren.sh
  if [ "$(dpkg --print-architecture)" != "amd64" ]; then
    echo "   Audiveris gibt es nur für 64-Bit-PCs (amd64) – übersprungen."
  else
    sudo apt-get install -y -q curl >/dev/null
    VERSION_ID="$(. /etc/os-release && echo "${VERSION_ID:-}")"
    URL="$(curl -fsSL https://api.github.com/repos/Audiveris/audiveris/releases/latest | python3 -c '
import json, sys
wunsch = sys.argv[1]
debs = [a["browser_download_url"] for a in json.load(sys.stdin).get("assets", [])
        if a["name"].endswith("x86_64.deb") and "ubuntu" in a["name"]]
passend = [u for u in debs if "ubuntu" + wunsch + "-" in u]
print((passend or sorted(debs))[-1] if debs else "")' "$VERSION_ID" || true)"
    if [ -z "$URL" ]; then
      echo "   Kein passendes Audiveris-Paket gefunden – bitte später von Hand installieren (siehe README)."
    else
      echo "   lade $(basename "$URL") …"
      DEB="$(mktemp -d)/$(basename "$URL")"
      curl -fL --progress-bar -o "$DEB" "$URL"
      # Das Audiveris-Paket legt einen Startmenü-Eintrag an; ohne Desktop fehlen die Ordner dafür
      # und die Einrichtung bricht ab ("No writable system menu directory found").
      sudo mkdir -p /usr/share/applications /usr/share/desktop-directories
      sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q "$DEB" || \
        echo "   Installation von Audiveris fehlgeschlagen – das Notenarchiv läuft trotzdem, nur ohne MusicXML."
      rm -f "$DEB"
    fi
    bash linux/audiveris_bibliotheken.sh || true
    if [ "$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)" -lt 3500 ]; then
      echo "   Hinweis: Die Notenerkennung braucht viel Speicher; mit weniger als 4 GB RAM kann sie langsam sein oder abbrechen."
    fi
  fi
fi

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

schritt "Tägliche Sicherung einrichten (03:00 Uhr, nur Änderungen, 14 Tage / 8 Wochen / 12 Monate)"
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

schritt "Tägliche Prüfung der Festplatten-Gesundheit einrichten"
bash "$ORDNER/linux/festplatte_einrichten.sh" || echo "   übersprungen – später:  bash linux/festplatte_einrichten.sh"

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
  echo
  echo "Die erste Sicherung (heute Nacht um 03:00) erzeugt ein Passwort. Ohne dieses lassen sich die"
  echo "Sicherungen nicht öffnen – danach einmal anzeigen und gut aufbewahren:"
  echo "    cat ~/.config/notenarchiv/sicherung-passwort"
else
  echo "Der Dienst ist nicht gestartet. Fehler anzeigen mit:  journalctl -u notenarchiv -n 50"
  exit 1
fi
