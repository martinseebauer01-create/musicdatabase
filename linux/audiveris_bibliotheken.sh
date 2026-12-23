#!/usr/bin/env bash
# Systembibliotheken, die Audiveris braucht, auf einem Server ohne Desktop nachinstallieren.
# Audiveris 5.11 lädt beim Start GTK 3 (auch im Batch-Betrieb ohne Bildschirm); fehlt es, bricht jede
# Erkennung sofort mit "Unable to load library 'gtk-3'" ab.
#
#   bash linux/audiveris_bibliotheken.sh
set -uo pipefail

[ -x /opt/audiveris/bin/Audiveris ] || exit 0      # ohne Audiveris nichts zu tun

fehlt() { ! /sbin/ldconfig -p 2>/dev/null | grep -q "$1"; }

if fehlt "libgtk-3.so"; then
  echo "==> Notenerkennung: Grafikbibliothek GTK 3 für Audiveris installieren (einmalig)"
  sudo apt-get update -q >/dev/null || true
  # Paketname je nach Ubuntu-Version: ab 24.04 "libgtk-3-0t64", davor "libgtk-3-0"
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends libgtk-3-0t64 >/dev/null 2>&1 || \
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends libgtk-3-0 >/dev/null 2>&1 || true
  if fehlt "libgtk-3.so"; then
    echo "   GTK 3 konnte nicht installiert werden – bitte von Hand:  sudo apt install libgtk-3-0t64"
    exit 1
  fi
  echo "   GTK 3 ist installiert."
fi
exit 0
