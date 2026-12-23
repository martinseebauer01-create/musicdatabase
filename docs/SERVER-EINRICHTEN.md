# Notenarchiv auf einem alten PC einrichten – Schritt für Schritt

Ergebnis am Ende: Ein alter PC läuft als Server mit **Ubuntu Server 24.04 LTS**, das Notenarchiv startet von selbst,
sichert sich täglich, erkennt Noten (MusicXML) und ist **von überall per HTTPS** erreichbar – für Musikanten ohne
Zusatzprogramm, für dich zur Wartung per SSH.

Zeitbedarf: etwa 1–2 Stunden.

---

## 0. Was du brauchst

| | |
|---|---|
| **Alter PC** | 64-Bit-Prozessor (praktisch jeder PC ab ca. 2010), **mind. 2 GB RAM, besser 4 GB** (für die Notenerkennung), mind. 30 GB Festplatte – eine SSD ist ideal |
| **USB-Stick** | mind. 8 GB – **wird gelöscht** |
| **Netzwerkkabel** | PC per Kabel an den Router (zuverlässiger als WLAN) |
| **Bildschirm + Tastatur** | nur für die Installation, danach nicht mehr |
| **Dein Windows-PC** | zum Erstellen des USB-Sticks und später zur Fernwartung |

> ⚠️ Die Festplatte des alten PCs wird komplett gelöscht. Vorher alles Wichtige davon sichern.

**Warum Ubuntu Server 24.04 LTS?** Kostenlos, 5 Jahre Sicherheitsupdates (bis 2029, mit kostenlosem Ubuntu Pro bis 2034),
läuft sparsam ohne grafische Oberfläche – und für genau diese Version (und 22.04) gibt es fertige Pakete der
Notenerkennung Audiveris. Nimm **nicht** 26.04 oder Debian, solange Audiveris dafür kein Paket anbietet.

---

## 1. USB-Stick erstellen (am Windows-PC)

1. **Ubuntu Server 24.04 LTS** herunterladen: <https://ubuntu.com/download/server> → „Download 24.04.x LTS“
   (Datei `ubuntu-24.04.x-live-server-amd64.iso`, ca. 3 GB).
2. **Rufus** herunterladen: <https://rufus.ie> (die „Portable“-Version reicht).
3. Rufus starten → USB-Stick auswählen → **AUSWAHL** → die ISO-Datei → **START**.
   - Fragt Rufus nach dem Schreibmodus: **„ISO-Abbild-Modus“** wählen.
   - Bei sehr alten PCs (vor ca. 2012, ohne UEFI): Partitionsschema **MBR** statt GPT.

## 2. Alten PC vom USB-Stick starten

1. Stick, Netzwerkkabel, Bildschirm und Tastatur anschließen, PC einschalten.
2. Gleich beim Start das **Bootmenü** öffnen – je nach Hersteller **F12**, **F11**, **F10**, **F8** oder **Esc**
   (wird oft kurz unten am Bildschirm angezeigt) – und den USB-Stick wählen.
3. Nebenbei im **BIOS/UEFI-Setup** (meist **Entf/Del** oder **F2**), falls vorhanden:
   - **„Restore on AC Power Loss“ / „After Power Failure“ → „Power On“**: Der PC startet nach einem Stromausfall von selbst.
   - Startet der Stick nicht: **Secure Boot** testweise ausschalten.

## 3. Ubuntu Server installieren

Im Installer mit Pfeiltasten, Tab und Enter bedienen. Die wichtigen Stellen:

| Bildschirm | Auswahl |
|---|---|
| Sprache | **Deutsch** (oder English) |
| Tastatur | **German** / German |
| Installationsart | **Ubuntu Server** (nicht „minimized“) |
| Netzwerk | Kabelverbindung bekommt automatisch eine Adresse (z.B. `192.168.1.50`) – **notieren** |
| Proxy / Mirror | leer lassen / Vorgabe übernehmen |
| Speicher | **„Use an entire disk“** → die Festplatte des PCs (nicht den USB-Stick!) → Weiter → **Continue** bestätigen |
| Profil | Dein Name · Servername **`notenarchiv`** · Benutzername z.B. **`archiv`** · **sicheres Passwort** (aufschreiben!) |
| Ubuntu Pro | **Skip for now** |
| SSH | ✅ **Install OpenSSH server** ankreuzen |
| Featured Server Snaps | **nichts** auswählen |

Installation abwarten → **Reboot Now** → USB-Stick abziehen, wenn dazu aufgefordert.

## 4. Erste Anmeldung und Grundeinstellungen (am alten PC)

Mit Benutzername und Passwort anmelden, dann nacheinander eingeben:

```bash
sudo apt update && sudo apt full-upgrade -y
sudo timedatectl set-timezone Europe/Vienna
ip -br a
```

Die letzte Zeile zeigt die **IP-Adresse** (bei `enp…` oder `eth…`, z.B. `192.168.1.50/24` → Adresse ist `192.168.1.50`).

**Feste Adresse im Router:** Im Router (z.B. `http://192.168.1.1` oder Fritz!Box: `http://fritz.box`) unter
*Heimnetz / DHCP / Geräte* beim Gerät **notenarchiv** „**immer dieselbe IP-Adresse zuweisen**“ einschalten.

Ab jetzt brauchst du Bildschirm und Tastatur am alten PC nicht mehr.

## 5. Vom Windows-PC aus verbinden (SSH)

Am Windows-PC **PowerShell** oder **Terminal** öffnen:

```powershell
ssh archiv@192.168.1.50
```

(Benutzername und IP-Adresse anpassen.) Beim ersten Mal mit `yes` bestätigen, dann das Passwort eingeben –
beim Tippen erscheinen keine Zeichen, das ist normal. Alle folgenden Befehle gibst du in diesem Fenster ein.

## 6. Notenarchiv installieren

### 6a. Zugangsschlüssel für GitHub (das Repository ist privat)

Auf github.com angemeldet: **Profilbild → Settings → Developer settings → Personal access tokens →
Fine-grained tokens → Generate new token**

- Name: `notenarchiv-server`, Ablauf: z.B. 1 Jahr
- Repository access: **Only select repositories → musicdatabase**
- Permissions → Repository → **Contents: Read-only**
- **Generate** → den Token kopieren (wird nur einmal angezeigt)

### 6b. Herunterladen und installieren

```bash
git config --global credential.helper store
git clone https://github.com/martinseebauer01-create/musicdatabase.git notenarchiv
```

Benutzername: dein GitHub-Name · Passwort: **den Token einfügen** (Rechtsklick fügt im Windows-Terminal ein).
Der Token wird gespeichert, damit spätere Updates ohne Nachfrage gehen; er darf nur lesen.

```bash
bash notenarchiv/linux/installieren.sh
```

Das Skript fragt einmal nach deinem Passwort und richtet alles ein: Python, Texterkennung, **Audiveris**
(Notenerkennung), automatische Sicherheitsupdates, den Dienst (Start beim Hochfahren, Neustart nach Fehlern)
und die tägliche Sicherung. Am Ende steht die Adresse, z.B. `http://192.168.1.50:5000`.

### 6c. Testen

Am Windows-PC oder Tablet im selben WLAN `http://192.168.1.50:5000` öffnen.

- **Neuer Start ohne Daten:** Beim ersten Aufruf legst du den Administrator an.
- **Daten von PythonAnywhere übernehmen:** zuerst Schritt 7, danach anmelden wie gewohnt.

## 7. Daten von PythonAnywhere übernehmen (optional)

1. Auf PythonAnywhere → **Consoles → Bash**:
   ```bash
   cd ~/musicdatabase && zip -r daten.zip daten
   ```
2. Reiter **Files** → Ordner `musicdatabase` → `daten.zip` herunterladen (landet z.B. in *Downloads*).
3. Am Windows-PC in PowerShell (**nicht** im SSH-Fenster):
   ```powershell
   scp $HOME\Downloads\daten.zip archiv@192.168.1.50:~
   ```
4. Im SSH-Fenster:
   ```bash
   bash notenarchiv/linux/wiederherstellen.sh ~/daten.zip
   ```

Benutzer, Passwörter, Noten, Mappen und Einstellungen sind übernommen. Alle vorhandenen Stimmen kommen
automatisch in die Notenerkennung (das kann bei vielen Stimmen über Nacht laufen).

## 8. Fernzugriff einrichten – mit Tailscale

Tailscale erledigt beides, ohne Portfreigabe im Router:

- **Für dich:** sichere Fernwartung per SSH von überall.
- **Für die Musikanten:** eine öffentliche **HTTPS-Adresse** (Tailscale *Funnel*), die auf jedem Tablet ohne
  Zusatzprogramm funktioniert. Mit HTTPS klappt auch „Bildschirm bleibt an“ beim Auftritt.

Für einen Verein ist der kostenlose Plan ausreichend.

### 8a. Konto anlegen
Auf <https://tailscale.com> → **Get started** → mit Google-, Microsoft- oder GitHub-Konto anmelden.

### 8b. Server verbinden (SSH-Fenster)

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Es erscheint ein Link – im Browser öffnen und den Server bestätigen.

### 8c. Deinen Windows-PC verbinden
Tailscale für Windows installieren (<https://tailscale.com/download>) und mit **demselben Konto** anmelden.
Ab dann geht die Fernwartung **von überall** (auch unterwegs):

```powershell
ssh archiv@notenarchiv
```

### 8d. Öffentliche Adresse für die Musikanten (Funnel)

```bash
sudo tailscale funnel --bg 5000
```

- Beim ersten Mal zeigt Tailscale einen Link, um *Funnel* (und HTTPS) für dein Konto freizuschalten → öffnen, bestätigen,
  Befehl noch einmal ausführen.
- Die Adresse anzeigen: `tailscale funnel status` → z.B. **`https://notenarchiv.tail1234.ts.net`**
- Diese Adresse bekommen alle Musikanten (Lesezeichen bzw. „Zum Home-Bildschirm“ / „App installieren“ am Tablet).
  Nur über diese **https**-Adresse speichern die Geräte die Noten für die **Offline-Ansicht** – über die lokale Adresse
  `http://192.168…` geht das nicht (Sicherheitsregel der Browser).
- Die Freigabe bleibt auch nach Neustarts bestehen. Ausschalten: `sudo tailscale funnel reset`.

> 🔐 Mit Funnel ist das Notenarchiv **im Internet erreichbar**. Deshalb: **starke Passwörter**, vor allem für Admin
> und Archivare; Benutzer, die nicht mehr dabei sind, löschen. Sicherheitsupdates laufen automatisch.

### 8e. Reiter „Notenarchiv“ auf der Vereinswebsite (Jimdo Creator)

1. Bei Jimdo anmelden → Website auswählen → **Bearbeiten**.
2. Mit der Maus über die Navigation → **Navigation bearbeiten** → **Neue Seite** anlegen, Name z.B. **Notenarchiv**.
3. Neben der neuen Seite auf das **Kettenglied-Symbol (Externer Link)** klicken.
4. Die Funnel-Adresse aus 8d einfügen (z.B. `https://notenarchiv.tail1234.ts.net`) → **Enter** → speichern.

Externe Links in der Navigation gibt es in den Creator-Premium-Paketen (wer eine eigene Domain hat, hat eines).

**Warum keine Subadresse wie `noten.tmk-weissenbach-enns.at`?** Die Domain ist bei Jimdo registriert
(Registrar InterNetX, Nameserver ns13/ns14.jimdo.com). Jimdo bietet für solche Domains laut Hilfe-Center *keine
individuellen DNS-Einstellungen* an – eine Subdomain kann also nicht auf den eigenen Server zeigen. Möglich wäre das nur,
wenn die Domain zu einem Anbieter mit DNS-Verwaltung umzieht (Website dann per CNAME weiter bei Jimdo) oder mit einer
zweiten, eigenen Domain nur für das Notenarchiv.

**Alternative mit eigener Adresse** (z.B. `noten.musikkapelle.at`): *Cloudflare Tunnel*. Dafür muss die Domain
bei Cloudflare verwaltet werden – sag Bescheid, dann ergänze ich die Anleitung dafür.

## 9. Einrichten in der App

Als Admin anmelden:

1. **Noten einlesen → Notenerkennung:** sollte „fertig / warten“ zeigen, ohne den Hinweis „nicht installiert“.
2. **Noten einlesen → E-Mail-Import einrichten:** Scan-Postfach eintragen, Abruf-Intervall wählen
   (siehe README, Abschnitt „Scans per E-Mail“). Am Drucker diese Adresse als Scan-Ziel speichern.
3. Einen Probe-Scan schicken und nach ein paar Minuten unter **Prüfen** nachsehen.

## 10. Im Alltag

| Aufgabe | Befehl (im SSH-Fenster) |
|---|---|
| Neue Version einspielen (sichert vorher) | `bash notenarchiv/linux/aktualisieren.sh` |
| Läuft alles? | `systemctl status notenarchiv` |
| Was ist passiert? (Protokoll, Beenden mit Strg+C) | `journalctl -u notenarchiv -f` |
| Neu starten | `sudo systemctl restart notenarchiv` |
| Server neu starten / ausschalten | `sudo reboot` / `sudo poweroff` |
| Sicherung von Hand | `bash notenarchiv/linux/sichern.sh` |
| Sicherungsstände anzeigen | `bash notenarchiv/linux/wiederherstellen.sh` |
| Sicherung zurückspielen (neuester Stand / bestimmter Stand) | `bash notenarchiv/linux/wiederherstellen.sh latest` / `… <Stand-ID>` |
| Sicherungs-Passwort anzeigen (gut aufbewahren!) | `cat ~/.config/notenarchiv/sicherung-passwort` |
| Festplatten-Prüfung einrichten (einmalig, macht `aktualisieren.sh` sonst selbst) | `bash notenarchiv/linux/festplatte_einrichten.sh` |

**Auf einen Blick:** Im Notenarchiv zeigt der Reiter **Server** (nur Administrator) Speicherplatz, letzte Sicherung,
Festplatten-Gesundheit, Speicher, Temperatur, „Neustart nötig“ u.a. mit Ampel. Steht dort etwas auf Rot, erscheint
eine Warnung oben auf jeder Seite. Die Festplatten-Gesundheit prüft ein kleines Programm täglich um 04:00 als root
(`/usr/local/sbin/notenarchiv-festplatte`, Ergebnis in `/var/lib/notenarchiv/festplatte.json`) – die App selbst
bekommt dafür keine Root-Rechte.

**Wie gesichert wird:** Jede Nacht um 03:00 mit *restic* nach `~/notenarchiv-sicherungen/restic`. Gespeichert wird
nur, was sich seit dem letzten Mal geändert hat, verschlüsselt. Es bleiben die Stände der letzten 14 Tage, 8 Wochen
und 12 Monate, und alle zusammen brauchen kaum mehr Platz als eine einzige Kopie des Archivs. Sonntags wird ein Teil
der Sicherung probehalber gelesen; Fehler zeigt der Reiter **Server** rot an.

> ⚠️ **Das Sicherungs-Passwort** (`cat ~/.config/notenarchiv/sicherung-passwort`) einmal anzeigen und außerhalb des
> Servers aufbewahren (Passwort-Manager oder Papier im Notenarchiv-Schrank). Ohne Passwort lassen sich die Sicherungen
> nicht öffnen – auch nicht nach einem Plattendefekt.

Die Sicherung liegt auf derselben Platte wie das Archiv. Sie schützt vor versehentlichem Löschen und kaputten Daten,
nicht aber vor einem Plattendefekt, Diebstahl oder Brand – dafür regelmäßig zusätzlich auf eine externe Platte sichern.

Bis dahin kannst du die Sicherung auf deinen Windows-PC holen (in PowerShell). Öffnen lässt sie sich dort mit
restic für Windows und dem Passwort:

```powershell
scp -r archiv@notenarchiv:~/notenarchiv-sicherungen/restic C:\Notenarchiv-Sicherung
```

## 11. Wenn etwas nicht geht

| Problem | Lösung |
|---|---|
| Seite nicht erreichbar im WLAN | Läuft der PC? `systemctl status notenarchiv` · richtige IP? `ip -br a` |
| Funnel-Adresse geht nicht | `tailscale funnel status` · `sudo tailscale up` · Funnel im Tailscale-Konto freigeschaltet? |
| `ssh` fragt „host key changed“ | nach Neuinstallation normal: `ssh-keygen -R 192.168.1.50` und neu verbinden |
| Notenerkennung „nicht installiert“ | `ls /opt/audiveris/bin/Audiveris` – fehlt es: `bash notenarchiv/linux/installieren.sh` erneut ausführen |
| Notenerkennung sehr langsam | normal bei alten PCs (1–3 Minuten je Stimme); sie arbeitet im Hintergrund weiter |
| Passwort des Servers vergessen | am PC beim Start im GRUB-Menü „Advanced options → recovery mode → root“, dann `mount -o remount,rw /` und `passwd archiv` |
| Fehlermeldungen schicken | Ausgabe von `journalctl -u notenarchiv -n 50` |
