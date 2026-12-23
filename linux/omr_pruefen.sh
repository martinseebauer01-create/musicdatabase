#!/usr/bin/env bash
# Prüft die Notenerkennung (Audiveris) auf diesem Server und zeigt, woran sie scheitert.
# Ändert nichts – nur lesen und ein Probelauf in einem Temp-Ordner.
#
#   bash linux/omr_pruefen.sh            (Probelauf mit einer Stimme, die gewartet hat oder fehlgeschlagen ist)
#   bash linux/omr_pruefen.sh 42         (Probelauf mit Stimme Nr. 42 – die Nummer steht in der Adresse /stimme/42)
set -uo pipefail
ORDNER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ORDNER"
titel() { echo; echo "==> $*"; }

titel "Rechner"
echo "   Architektur: $(dpkg --print-architecture 2>/dev/null || uname -m)   System: $(. /etc/os-release && echo "$PRETTY_NAME")"
awk '/MemTotal/ {printf "   Arbeitsspeicher: %.1f GB", $2/1048576} /MemAvailable/ {printf " (frei: %.1f GB)\n", $2/1048576}' /proc/meminfo
echo "   Prozessorkerne: $(nproc)"

titel "Audiveris"
if [ -x /opt/audiveris/bin/Audiveris ]; then
  echo "   gefunden: /opt/audiveris/bin/Audiveris"
  dpkg-query -W -f='   Paket: ${Package} ${Version} (${Status})\n' audiveris 2>/dev/null || echo "   (kein dpkg-Eintrag)"
else
  echo "   NICHT gefunden unter /opt/audiveris/bin/Audiveris"
  command -v Audiveris audiveris 2>/dev/null | sed 's/^/   im PATH: /'
  [ -n "${AUDIVERIS_CMD:-}" ] && echo "   AUDIVERIS_CMD=$AUDIVERIS_CMD"
fi
ls /opt/audiveris/lib/runtime/bin/java 2>/dev/null | sed 's/^/   mitgeliefertes Java: /'
if /sbin/ldconfig -p 2>/dev/null | grep -q "libgtk-3.so"; then
  echo "   GTK 3 (braucht Audiveris): vorhanden"
else
  echo "   GTK 3 (braucht Audiveris): FEHLT  ->  bash linux/audiveris_bibliotheken.sh"
fi

titel "Dienst-Protokoll (Notenerkennung, letzte 15 Meldungen)"
journalctl -u notenarchiv --no-pager -n 3000 2>/dev/null | grep -i "notenerkennung\|audiveris\|omr\|killed\|out of memory" | tail -15 \
  || echo "   (kein Zugriff aufs Protokoll – ggf. mit sudo ausführen)"
journalctl -k --no-pager 2>/dev/null | grep -i "out of memory\|oom-kill" | tail -3 | sed 's/^/   KERNEL: /'

titel "Stimmen in der Datenbank"
.venv/bin/python - "${1:-}" <<'PY'
import os, sys, sqlite3, time
sys.path.insert(0, ".")
os.environ.setdefault("NOTENARCHIV_DATEN", os.path.join(os.getcwd(), "daten"))
db = os.path.join(os.environ["NOTENARCHIV_DATEN"], "noten.db")
con = sqlite3.connect(db); con.row_factory = sqlite3.Row
for r in con.execute("""SELECT s.omr_status, COUNT(*) n FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                     WHERE st.geloescht IS NULL GROUP BY 1 ORDER BY 2 DESC"""):
    print(f"   {r['omr_status'] or '?':10} {r['n']}")
fehler = con.execute("""SELECT s.id, st.titel, s.stimme, s.omr_meldung FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                        WHERE s.omr_status='fehler' ORDER BY s.id DESC LIMIT 8""").fetchall()
if fehler:
    print("\n   Letzte Fehlermeldungen:")
    for r in fehler:
        print(f"   #{r['id']} {r['titel']} – {r['stimme']}: {r['omr_meldung']}")
try:
    funktion = con.execute("SELECT wert FROM einstellungen WHERE schluessel='funktion_omr'").fetchone()
    if funktion and funktion[0] == "0":
        print("\n   ACHTUNG: Die Notenerkennung ist unter „Verwaltung → Funktionen“ ausgeschaltet.")
except sqlite3.Error:
    pass

# ---- Probelauf
import omr_noten
wahl = sys.argv[1]
if wahl:
    r = con.execute("SELECT id, datei FROM stimmen WHERE id=?", (int(wahl),)).fetchone()
else:
    r = con.execute("""SELECT s.id, s.datei FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                       WHERE st.geloescht IS NULL AND s.omr_status IN ('fehler','wartet')
                       ORDER BY s.omr_status='fehler' DESC, s.id DESC LIMIT 1""").fetchone()
programm = omr_noten.audiveris_finden()
if not r or not programm:
    print("\n   Kein Probelauf (" + ("Audiveris fehlt" if not programm else "keine passende Stimme") + ").")
    sys.exit()
pdf = os.path.join(os.environ["NOTENARCHIV_DATEN"], "pdfs", r["datei"])
print(f"\n==> Probelauf mit Stimme #{r['id']} (dauert bis zu einigen Minuten) …")
import subprocess, tempfile, glob
arbeit = tempfile.mkdtemp(prefix="omr-test-")
ein = os.path.join(arbeit, "stimme.pdf")
try:
    print("   Seitengröße angepasst" if omr_noten.pdf_vorbereiten(pdf, ein) else "   Seitengröße unverändert")
except Exception as e:
    print(f"   Vorbereiten fehlgeschlagen ({e}) – nehme die Original-PDF"); import shutil; shutil.copyfile(pdf, ein)
t = time.time()
try:
    e = subprocess.run([programm, "-batch", "-transcribe", "-export", "-output", arbeit, "--", ein],
                       capture_output=True, text=True, errors="replace", timeout=20 * 60)
    ausgabe, rc = e.stdout + e.stderr, e.returncode
except subprocess.TimeoutExpired:
    ausgabe, rc = "", "Zeitlimit (20 Min.) überschritten"
print(f"   Dauer: {time.time() - t:.0f} s, Rückgabewert: {rc}")
mxl = glob.glob(os.path.join(arbeit, "**", "*.mxl"), recursive=True)
print(f"   MusicXML-Dateien erzeugt: {len(mxl)}")
wichtig = [z for z in ausgabe.splitlines()
           if any(w in z for w in ("ERROR", "Exception", "OutOfMemory", "Error:", "Caused by", "Killed"))]
print("\n   Fehlerzeilen:" if wichtig else "\n   Keine Fehlerzeilen.")
for z in wichtig[:20]:
    print("   " + z[:240])
print("\n   Letzte Zeilen der Ausgabe:")
for z in ausgabe.splitlines()[-12:]:
    print("   " + z[:240])
print(f"\n   (Arbeitsordner zum Nachsehen: {arbeit})")
PY
