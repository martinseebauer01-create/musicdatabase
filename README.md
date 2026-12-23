# 𝄞 Notenarchiv

Web-App für Musikkapellen: Noten als PDF einlesen, automatisch Titel, Stimme, Komponist und
Arrangeur aus dem Notenkopf auslesen, in einer Datenbank speichern und über **Mappen** an die
Musikanten verteilen – jeder sieht nur seine eigene Stimme.

## Rollen

| Rolle | Darf |
|---|---|
| **Administrator** | Benutzer anlegen, Rollen vergeben, Passwörter zurücksetzen, **Instrumente** verwalten (hinzufügen, löschen, Reihenfolge), den **Papierkorb** endgültig leeren, den **Server-Zustand** ansehen, **Funktionen** ein- und ausschalten, Termine anlegen – plus alles, was der Archivar darf |
| **Archivar** | PDFs einlesen, erkannte Daten prüfen und bearbeiten, Noten herunterladen/exportieren, Mappen zusammenstellen und für Musikanten freigeben, Musikanten ihre Stimmen zuordnen, Gelöschtes aus dem Papierkorb zurückholen |
| **Kapellmeister** | sieht alle Mappen mit allen Stimmen, vor allem die **Partitur** (Direktion); steuert **Live** (Probe & Auftritt); legt **Termine** an; kann sonst nichts ändern |
| **Obmann/Organisation** | wie ein Musikant (eigene Instrumente, Noten, Notizen) und legt zusätzlich **Termine** an, ändert und löscht sie |
| **Musikant** | hat ein oder mehrere Instrumente (z. B. Posaune); sieht in freigegebenen Mappen nur Stimmen dieser Instrumente, blättert darin wie in einer echten Mappe, wählt je Stück seine Stimme (auch registerübergreifend), schreibt eigene Notizen hinein, vertritt fehlende Kollegen aus seinem Register; hat seine Stimmen **offline** am Gerät |

**Musikanten ohne Anmeldung:** Wer die App nicht nutzt, aber seine Noten gedruckt bekommt, wird unter
„Verwaltung → Musikanten“ mit *＋ Musikant ohne Anmeldung* angelegt (Name und Instrumente genügen; der Admin kann
unter „Benutzer“ auch einfach das Passwort leer lassen). Er kann sich nicht anmelden, lässt sich aber in Mappen
aufnehmen, bekommt eine Stimme und zählt in der Besetzung und beim **Drucken** mit. In „Live“ und bei „Termine“
erscheint er nicht. Soll er später doch die App nutzen: unter „Benutzer“ ein Startpasswort vergeben und „Anmeldung“ anhaken.

**Passwörter:** Wer vom Administrator angelegt wird (oder ein neues Passwort von ihm bekommt), muss beim ersten
Anmelden ein eigenes Passwort vergeben, bevor er etwas anderes öffnen kann. In der Benutzerliste steht bis dahin „Startpasswort“.

## Ablauf

1. **Noten einlesen** – eine oder viele PDFs per Drag & Drop hochladen.
   Eingescannte Seiten werden dabei automatisch **richtig gedreht** (quer oder auf dem Kopf gescannt) und
   **gerade gerückt**, wenn sie ein paar Grad schief liegen (ab 0,3°, bis 8°). Quer/hochkant erkennt das Archiv an
   den Notenlinien; ob eine Seite auf dem Kopf steht, an der **Schrift** (Titel, Stimme, Komponist, Copyright werden
   probeweise in beiden Richtungen gelesen – verkehrte Buchstaben ergeben keine Wörter), sonst am Notenschlüssel am
   Zeilenanfang. Titelblätter ohne Noten richten sich nach der Schrift allein (braucht Tesseract).
   **Doppelseiten** (zwei Notenseiten nebeneinander eingescannt, z.B. ein aufgeschlagenes Heft) werden in der Mitte
   geteilt – am weißen Rand oder am dunklen Falz – und jede Hälfte für sich gerade gerückt. Echte Querseiten
   (Marschbuch), deren Notenlinien durchlaufen, bleiben ganz.
   **Weiße Ränder** rund um die Noten werden abgeschnitten (ein schmaler Rand bleibt; dunkle Scannerkanten zählen
   nicht als Inhalt) – auf Tablet und Handy erscheinen die Noten dadurch größer. Am Computer gesetzte PDFs bleiben,
   wie sie sind.
   Dauert etwa 2 Sekunden pro Seite, bei Doppelseiten etwa 8. Auf der Seite einer Stimme gibt es unter **Scan ausrichten** zusätzlich
   *Automatisch* (für früher eingelesene Noten: dreht, rückt gerade, schneidet Ränder ab, teilt Doppelseiten) und *↻ 90° / ↺ 90° / 180°* von Hand – Notizen der Musikanten drehen bzw. wandern mit,
   und erkannte Noten werden nach einer Drehung neu erkannt.
2. **Prüfen** – die automatisch erkannten Angaben in einer Tabelle kontrollieren und übernehmen.
   Gleicher Titel = gleiches Stück: alle Stimmen werden unter einem Stück zusammengefasst.
   **Ganze Stimmensätze** (eine PDF mit allen Stimmen eines Stücks) werden automatisch an den
   Stimmenanfängen aufgetrennt; alle Stimmen bekommen Titel, Komponist und Arrangeur des Stücks.
   Über **Aufteilen** lassen sich die Seitenbereiche korrigieren oder gescannte Sammel-PDFs von Hand aufteilen.
   **Auftrennen & sortiert speichern** (auf der Stück-Seite oder für angehakte Stücke im Archiv): Stimmen aus
   Sammel-PDFs, in denen noch mehrere Stimmen stecken, werden aufgetrennt (neue Stimmen erscheinen unter Prüfen),
   und alle Stimmen des Stücks werden in Partiturordnung als eine PDF gespeichert. Namen werden dabei nicht neu
   erkannt, von Hand Aufgeteiltes bleibt.
   **Eine PDF je Stück:** Beim Übernehmen unter Prüfen, beim Aufteilen und mit diesem Knopf werden alle Stimmen eines
   Stücks sortiert in eine PDF gelegt; jede Stimme verweist auf ihre Seiten darin („Stück - alle Stimmen.pdf (S. 3–4)“).
   Die ursprünglichen Scan-Dateien werden danach gelöscht. Aufteilen arbeitet dann auf dieser Stück-PDF.
3. **Musikanten** – jedem Musikanten seine Instrumente geben (z. B. „Posaune“).
   In der **Mappe** bekommt jeder bei der Freigabe eine Standard-Stimme (z. B. „1. Posaune“), unter **Besetzung**
   lassen sich Abweichungen je Stück eintragen (z. B. bei „Ein Leben lang“ „2. Tenorhorn“). Der Musikant sieht diese
   Stimme, kann aber selbst auf eine andere seiner Instrumente umschalten.
4. **Mappen** – Stücke, die die Kapelle gerade spielt, in eine Mappe legen und für Musikanten freigeben.
   Stücke stehen standardmäßig alphabetisch; auf Wunsch „eigene Reihenfolge“.
   **Drucken** liefert für jeden Musikanten eine PDF mit seiner festgelegten Stimme aus allen Stücken der Mappe –
   einzeln, als ZIP oder alles in einer PDF für die physischen Mappen.

**Doppelte Stimmen:** Wird eine Stimme eingelesen, die es im Stück schon gibt, zeigt „Prüfen“ den Hinweis
„bereits vorhanden“, beide Fassungen nebeneinander und die Wahl *alte behalten / neue behalten / beide behalten*.

**Termine:** Kapellmeister, Obmann/Organisation und Administrator legen im Reiter „Termine“ Proben, Auftritte und
Sonstiges an (Datum, Uhrzeit, Ort, Beschreibung). Jeder Musikant tippt bei einem Termin auf **✔ Ich komme** oder
**✘ Ich komme nicht** und kann eine Bemerkung dazuschreiben („komme 20 Min. später“). Die Zahl am Reiter zeigt, wie viele
kommende Termine man noch nicht beantwortet hat. Ein Tipp auf einen Termin zeigt **„Wer ist dabei?“ nach Registern**
(Dirigent, dann die Instrumente in Partiturordnung): Zusagen, Absagen mit Bemerkung und wer noch nicht geantwortet hat;
Register ohne Zusage sind markiert. Ab Beginn des Termins lassen sich Antworten nicht mehr ändern.

**Funktionen (Admin):** Unter „Funktionen“ schaltet der Administrator Termine, Live, handschriftliche Notizen und die
Notenerkennung für alle ein oder aus. Ausgeschaltetes verschwindet aus allen Menüs und ist auch über die Adresse nicht
erreichbar; die Daten bleiben erhalten.

**Live (Probe & Auftritt):** Der Kapellmeister (oder Archivar) wählt im Reiter „Live“ eine Mappe und tippt bei einem Stück auf
**▶ spielen** bzw. „nächstes ▶“. Alle angemeldeten Musikanten springen innerhalb weniger Sekunden auf ihre Stimme
dieses Stücks – egal auf welcher Seite sie gerade sind. „Beenden“ beendet das.

**Wer ist da? (Live)** Neben den Noten sieht der Kapellmeister, welche Musikanten der Mappe da sind (wer das
Notenarchiv in der letzten Minute offen hatte), wer fehlt und wer für wen spielt. Bleibt dadurch eine Stimme unbesetzt,
erscheint ein Hinweis, z. B. „2. Posaune ist unbesetzt (Gabriel fehlt) – Martin und Maximilian spielen doppelt“.
Martin und Maximilian bekommen dann in Live den Vorschlag „Gabriel ist nicht da … Spiel doch Gabriels Stimme!“ –
ein Tipp auf *Übernehmen* genügt; sobald einer übernimmt, verschwindet der Vorschlag beim anderen. Über das Auswahlmenü
in der Leiste kann jeder Musikant auch selbst „für Gabriel“ spielen. Vertretungen gelten nur bis „Beenden“.
Die eigenen handschriftlichen Notizen erscheinen auch in Live (in der Vertretung die des Kollegen blass dazu).
Die Noten werden mit [PDF.js](https://mozilla.github.io/pdf.js/) direkt gezeichnet (funktioniert auch auf Tablets,
die eingebettete PDFs nicht anzeigen; wird beim Öffnen von jsDelivr geladen). **⛶ Vollbild** zeigt nur die Noten in voller
Bildschirmbreite (höhere Seiten scrollen nach unten); bei mehrseitigen Stücken nach links/rechts wischen.
Rechts tippen = weiter, links = zurück, Mitte = Leiste; Pfeiltasten/Blätterpedale gehen auch.
Das Vollbild bleibt beim Stückwechsel erhalten, und der Bildschirm bleibt (wo der Browser es erlaubt) an.

**Meine Noten – wie eine echte Notenmappe:** Der Musikant wählt eine Mappe und blättert darin: nur die Notenseiten,
Seite für Seite (wischen, links/rechts tippen, Pfeiltasten, Blätterpedal). Über die letzte Seite hinaus geht es ins nächste
Stück; ◀/▶ springen ganze Stücke. Ein Tipp auf den Titel öffnet das **Inhaltsverzeichnis mit Suche** (Titel, Komponist;
Taste „/“). Die Mappe merkt sich, wo man zuletzt war. Mitte tippen blendet die Leiste aus.

**Stimme je Stück / Stimmen tauschen:** In der Leiste wählt der Musikant für jedes Stück seine Stimme – aus allen seinen
Registern (z. B. Martin: 1. Posaune, 2. Posaune oder 1. Tenorhorn). Die Wahl bleibt für dieses Stück gespeichert und wird
offline vorgehalten. Unter *Einstellungen* bei der Mappe gibt es zusätzlich eine Standard-Stimme für die ganze Mappe
(z. B. 2. statt 1. Posaune, wenn zwei tauschen). Der Archivar sieht das in der **Besetzung** („selbst gewählt“); legt er
dort einen neuen Standard fest, gilt wieder seiner. Auch **Drucken** nimmt die getauschte Stimme.

**Vertretung:** Musikanten mit demselben Instrument in derselben Mappe bilden ein Register (z. B. Martin, Maximilian und
Gabriel = Posaune). Fehlt Gabriel, wählt Martin im Auswahlmenü **Vertretung** „für Gabriel“ – beim Blättern erscheint dann
in jedem Stück Gabriels Stimme. In der Stimmenauswahl (auch im Auftritt) steht, wer welche Stimme spielt, z. B. „2. Posaune (Gabriel)“.

**Handschriftliche Notizen:** ✏️ *Notizen* schaltet den Stift ein (Finger oder Eingabestift). Werkzeuge:
*Stift* (Schwarz, Rot, Blau, Grün), *Marker* (Gelb, Grün, Pink, Blau, Orange) – beide in drei Stärken –,
*Radierer* (nimmt nur den Teil eines Strichs weg, über den man wischt; der Rest bleibt) und *Ganzer Strich* (löscht
jeden berührten Strich vollständig), beide Radierer in drei Größen. *Zurück* nimmt jeden Schritt zurück, auch Radieren.
Mit **zwei Fingern** zoomt und verschiebt man beim Schreiben (mit Eingabestift genügt ein Finger); *100 %* setzt den Zoom
zurück. Notizen gehören dem Musikanten, nicht dem Archiv – die Noten im Archiv bleiben sauber.
Sehen kann sie nur er selbst und, **nur zum Ansehen** (blasser), wer ihn vertritt. Ohne Internet geschriebene Notizen
werden nachgereicht, sobald wieder Verbindung besteht.

**Online und offline ohne Umschalten:** Das Tablet/Handy speichert bei jeder Verbindung die eigene Stimme jedes Stücks
aller freigegebenen Mappen und gleicht sie ab. Die Ansicht ist mit und ohne Internet dieselbe; ohne Verbindung erscheint
nur ein kleines „offline“. Andere Stimmen (z. B. für eine Vertretung) gibt es nur online. Über „Zum Startbildschirm
hinzufügen“ / „App installieren“ startet das Notenarchiv wie eine App. Beim **Abmelden** werden die gespeicherten Noten vom
Gerät gelöscht. Voraussetzung: Aufruf über **https** (z. B. Tailscale-Funnel-Adresse) – über `http://192.168…` erlauben
Browser das nicht.

**Blättern wie in einer Bildergalerie:** Nach dem Abgleich wandelt das Gerät jede eigene Stimme im Hintergrund einmal in
fertige Seitenbilder um und legt sie im Gerätespeicher ab. Die ganze Mappe ist dann ein durchgehender Streifen: Wischen
(oder rechts tippen, Pfeiltaste, Blätterpedal) geht von der letzten Seite eines Stücks ohne Pause zur ersten des nächsten,
oben blitzt kurz der Titel auf. Es wird nichts mehr nachgeladen oder berechnet – auch ohne Internet. Mit **⤢ Ganze Seite**
passt jedes Blatt komplett auf den Bildschirm (sonst Bildschirmbreite, hohe Seiten scrollt man nach unten). Andere
Stimmen (Vertretung, Stimmenwahl) werden beim ersten Ansehen umgewandelt.

**Server-Zustand (nur Administrator):** Der Reiter **Server** zeigt mit Ampel Speicherplatz, letzte Sicherung,
Festplatten-Gesundheit, Arbeitsspeicher, Prozessorlast, Temperatur, Neustart/Updates, Laufzeit, Programmversion,
Notenerkennung, E-Mail-Import, Datenmenge und Benutzer – jeweils mit einem Hinweis, was zu tun ist. Gelb/rot erscheint
als Punkt neben „Server“, rot zusätzlich als Warnung oben auf jeder Seite. Die Seite zeigt nur an; gesteuert wird der
Server weiterhin über SSH. Was ein System nicht hat (z.B. unter Windows), bleibt grau oder fehlt.

**Papierkorb:** Gelöschte Stücke und Stimmen (auch verworfene doppelte Fassungen) kommen in den Papierkorb
(Archiv → 🗑 Papierkorb) und verschwinden sofort aus Mappen, Musikanten-Ansichten und Offline-Speicher.
**Wiederherstellen** holt sie zurück – auch in die Mappen, in denen sie waren; wurde inzwischen ein Stück mit gleichem
Titel neu eingelesen, werden beide zusammengeführt. Endgültig löschen (einzeln oder „Papierkorb leeren“) kann nur der Administrator.

## MusicXML (Notenerkennung)

Zu jeder Stimme erstellt das Archiv neben der PDF automatisch eine **MusicXML-Datei** (`.mxl`), die sich in
MuseScore, Sibelius, Finale, Dorico, Capella usw. öffnen und weiterbearbeiten lässt. Die Notenerkennung (OMR)
macht das freie Programm [Audiveris](https://github.com/Audiveris/audiveris) (unter Windows mit Version 5.11 ausprobiert).
Scans mit falsch eingetragener Seitengröße werden vorher angepasst; erkennt Audiveris mehrere Teile (z.B. Marsch
und Trio), werden sie zu einer Stimme zusammengefügt.

- **Installieren:** Linux: erledigt `linux/installieren.sh` (überspringen mit `OMR=nein`). Windows: von den
  [Audiveris-Releases](https://github.com/Audiveris/audiveris/releases) den Installer `…-windows-x86_64.msi`
  installieren. Anderer Ort: Umgebungsvariable `AUDIVERIS_CMD`. Audiveris braucht viel Speicher (ab 4 GB RAM).
- **Ablauf:** Neue und alle bereits vorhandenen Stimmen kommen in eine Warteschlange. Läuft das Archiv mit
  `server.py` (bzw. als Dienst), arbeitet es sie im Hintergrund nacheinander ab (je Stimme ca. 20 Sekunden bis einige
  Minuten). Sonst unter „Noten einlesen“ auf **Jetzt erkennen** oder `python omr_noten.py`.
- **Download:** im Stück („MusicXML“ neben „PDF“), bei der Stimme, für Musikanten bei ihrer Stimme und für den
  Kapellmeister bei der Partitur.
- **Prüfbericht:** Nach der Erkennung prüft das Archiv jeden Takt, ob die Notenwerte zur Taktart passen, und nennt
  die auffälligen Takte bei der Stimme („5 von 106 Takten rhythmisch auffällig: Takt 7, 15 …“, im Stück: „prüfen“).
  Falsche Tonhöhen findet diese Prüfung nicht. Leere Ergebnisse gelten als fehlgeschlagen.
- **Fehler korrigieren:** Automatisch erkannte Noten enthalten oft Fehler, besonders bei schlechten Scans (am besten
  300 dpi, Graustufen). Die korrigierte Fassung aus MuseScore (*Exportieren → MusicXML*) bei der Stimme hochladen –
  sie ersetzt die erkannte. „Noten neu erkennen“ startet die Erkennung erneut.
- Auf PythonAnywhere ist Audiveris nicht verfügbar; die Stimmen warten dort einfach.
- **Ansehen und mit der PDF vergleichen:** Jede erkannte (oder hochgeladene) MusicXML erscheint unter „Prüfen“ in
  *MusicXML mit der PDF vergleichen*. Die Vergleichsseite zeigt links die PDF, rechts die erkannten Noten als Notenbild
  (mit [OpenSheetMusicDisplay](https://opensheetmusicdisplay.org/), Taktnummern, Zoom). Rhythmisch auffällige Takte sind
  gelb hinterlegt; ein Tipp auf „Takt 31“ springt hin. Dann *✔ Stimmt überein* oder *✘ Weicht ab* (mit Notiz) – auf
  Wunsch geht es gleich zur nächsten Stimme. Abweichende Stimmen in MuseScore korrigieren und hochladen; jede neue
  Fassung muss wieder verglichen werden. Auf der Stimmenseite: *Ansehen & mit PDF vergleichen*.
- **Direkt korrigieren:** Auf der Vergleichsseite *✏️ Korrigieren* drücken, eine Note antippen und mit der Leiste
  verbessern: Tonhöhe ▲▼ (beachtet die Tonart), Oktave, ♭ ♮ ♯, Notenwert, Punkt, Triole (aus der Note und den zwei
  folgenden), Note ↔ Pause, Note einfügen/entfernen, Akkordton, Rückgängig. Die gelben Markierungen werden sofort neu
  berechnet. Am PC geht es auch mit Tasten (← → nächste Note, ↑ ↓ Tonhöhe, 1 2 4 8 6 Notenwert, . Punkt, 3 Triole,
  P Pause, Entf, Strg+Z). *Speichern* legt die korrigierte Fassung ab; die ursprünglich erkannte bleibt erhalten und
  lässt sich wiederherstellen. Die zweite Zeile der Leiste wirkt auf den ganzen **Takt**: *Tonart* (Generalvorzeichen
  ab diesem Takt bis zum nächsten Wechsel – Noten ohne eigenes Vorzeichen folgen automatisch), *‖:* und *:‖*
  (Wiederholung), *1.* / *2.* (Klammer; im Takt danach nochmal drücken verlängert sie), *Mehrtaktpause* (Anzahl Takte),
  *＋ Takt* (übersehene Takte einfügen) und *✕ Takt*. Leere Takte lassen sich durch Antippen des Takts wählen.
  Schlüssel, Taktart, Segno/Coda weiter in MuseScore.
- **Mehrtaktpausen:** Audiveris schreibt eine Mehrtaktpause als *einen* Takt; die Anzeige würde dann die folgenden
  Takte verschlucken. Die Vergleichsseite ergänzt die fehlenden leeren Takte automatisch (Hinweis über den Noten) –
  mit *Speichern* übernehmen. Liest Audiveris die Zahl über der Pause nicht, stimmt die Anzahl oft nicht: mit
  *Mehrtaktpause* korrigieren.
- **Zeilenabgleich mit dem Scan (automatisch):** Nach jeder Erkennung zählt das Archiv im Scan je Notenzeile die
  Taktstriche und Wiederholungszeichen (‖: und :‖) und vergleicht sie mit den erkannten Noten. Fehlen in einer Zeile
  nur Wiederholungszeichen, werden sie aus dem Scan übernommen. Fehlen Takte, liest Audiveris *nur diese Zeile* noch
  einmal, mit vergrößertem und geschärftem Bild; passt das Ergebnis zum Scan, wird es an der Stelle eingesetzt.
  Die Vergleichsseite zeigt den *Zeilenabgleich* (abweichende Zeilen mit Taktnummern zum Anspringen), die Prüfen-Seite
  ein Etikett je Stimme. Für ältere Stimmen: auf der Vergleichsseite *Auffällige Zeilen neu erkennen*. Die vorherige
  Fassung bleibt erhalten („Ursprünglich erkannte Fassung wiederherstellen“). Was danach noch abweicht, mit
  ✏️ Korrigieren ergänzen. Funktioniert mit Scans (ein Bild je Seite, mind. 800 Pixel), nicht mit digital gesetzten PDFs.
- **Klappt die Erkennung auf dem Server nicht?** `bash linux/omr_pruefen.sh` zeigt Speicher, Installation, Protokoll,
  die letzten Fehlermeldungen und macht einen Probelauf mit vollständiger Audiveris-Ausgabe (ändert nichts).
- Meldung „Unable to load library 'gtk-3'“: Audiveris braucht auch ohne Bildschirm die Bibliothek GTK 3.
  `bash linux/aktualisieren.sh` installiert sie automatisch (oder einzeln: `bash linux/audiveris_bibliotheken.sh`).
  Danach unter „Noten einlesen“ auf *fehlgeschlagene neu erkennen* tippen.

## Scans per E-Mail (ohne Browser)

Der Drucker scannt mit „Scan an E-Mail“ an eine **eigene Adresse nur für Noten**. Die App holt die Mails per
IMAP ab und liest angehängte PDFs ein. Die Scans landen unter „Prüfen“, mit Texterkennung und Auftrennen von Stimmensätzen.

1. Als Administrator unter **Noten einlesen → E-Mail-Import einrichten** IMAP-Server, Adresse, Passwort und die
   **freigegebenen Absender** eintragen (die Adresse, mit der der Drucker sendet; `@domain.at` erlaubt eine ganze Domain).
   Mails von anderen Absendern werden ignoriert und nur im Protokoll vermerkt.
2. Abrufen per Knopf „Jetzt E-Mails abrufen“, oder automatisch: Läuft das Archiv mit `server.py`/`start.bat`, holt es
   die Mails selbst alle paar Minuten ab (einstellbar). Sonst per Zeitplan `python mail_import.py` starten.

Die Mails bleiben im Postfach. Welche schon eingelesen sind, merkt sich die App, auch wenn sie im Mailprogramm gelesen wurden.
Das Postfach-Passwort steht in der Datenbank, deshalb ein eigenes Postfach bzw. ein **App-Passwort** verwenden (Gmail: zwingend).
**Hinweis PythonAnywhere:** Kostenlose Konten dürfen keine IMAP-Verbindungen aufbauen – dort funktioniert der Import nur mit bezahltem Konto. Auf einem eigenen PC gibt es diese Einschränkung nicht.

## Header-Erkennung

`pdf_header.py` liest den Text der ersten Seite samt Position und Schriftgröße:

- **Stimme**: Instrumentenbezeichnung wie „1. Trompete in B“, „Flügelhorn 2“, „II. Posaune“, „Es-Klarinette“ (wird vereinheitlicht)
- **Komponist / Arrangeur**: beschriftete Angaben („Musik:“, „Arr.:“, „bearb. von“) oder rechtsbündiger Text
- **Titel**: größte Schrift im Kopfbereich
- Fehlendes wird aus dem Dateinamen ergänzt, z. B. `Böhmischer Traum - 1. Flügelhorn.pdf`

Funktioniert mit PDFs aus Notensatzprogrammen (MuseScore, Sibelius, Finale, Dorico, Capella …).

**Gescannte Noten** (reines Bild) werden per Texterkennung gelesen (`ocr.py`, nur der Kopfbereich jeder Seite).
Dafür muss das Programm **Tesseract** installiert sein (Windows: `winget install UB-Mannheim.TesseractOCR`,
Linux: `apt install tesseract-ocr tesseract-ocr-deu`). Fehlt es, läuft die App trotzdem; die Angaben werden dann
beim Prüfen von Hand eingetragen bzw. über **Aufteilen** zugeordnet.

**Reihenfolge:** Stimmen werden überall in fester Partiturordnung angezeigt (Direktion, Piccolo, Flöte, Oboe, Fagott,
Klarinetten, Saxophone, Flügelhorn, Trompete, Horn, Tenorhorn, Bariton, Posaune, Tuba/Bass, Schlagwerk …, darin 1., 2., 3.).
Die Liste steht in `FAMILIEN` in `pdf_header.py`. „Alle Stimmen als eine PDF“ auf der Stück-Seite liefert alle Stimmen
in dieser Reihenfolge in einer Datei.

Test eines einzelnen PDFs: `python pdf_header.py datei.pdf`

## Starten unter Windows

Voraussetzung: Python 3.10 oder neuer (beim Installieren „Add python.exe to PATH“ anhaken).
Für gescannte Noten zusätzlich [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) mit Sprachpaket Deutsch.

- **`start.bat`** doppelklicken: startet den Server (Fenster offen lassen) und öffnet <http://localhost:5000>.
  Beim ersten Aufruf wird der Administrator angelegt.
- **`autostart_einrichten.bat`**: Das Notenarchiv startet ab dann bei jeder Anmeldung am PC unsichtbar im Hintergrund.
  `autostart_entfernen.bat` macht das rückgängig. Protokoll: `daten/server.log`.

`server.py` verwendet den Webserver *waitress* und ruft das Scan-Postfach automatisch ab (Intervall unter „E-Mail-Import“).

### Eigener PC als Server

- **Netzwerk:** Tablets und Handys im selben WLAN öffnen `http://<PC-Name>:5000` (die Adressen stehen beim Start im
  Fenster/Protokoll). Beim ersten Start fragt die Windows-Firewall: Zugriff für **private Netzwerke** erlauben.
  Im Router dem PC am besten eine feste IP-Adresse geben.
- **Energie:** In den Windows-Energieeinstellungen den Standby ausschalten, sonst ist das Archiv nicht erreichbar.
- **Von unterwegs / im Konzertsaal:** Den PC nicht direkt per Portfreigabe ins Internet stellen. Besser ist ein Tunnel mit
  HTTPS, z. B. *Tailscale* (nur eigene Geräte) oder *Cloudflare Tunnel* (öffentliche Adresse). Mit HTTPS funktioniert
  auch „Bildschirm bleibt an“ beim Auftritt, das Browser nur über HTTPS erlauben.
- **Umzug von PythonAnywhere:** Dort in der Bash-Konsole `cd ~/musicdatabase && zip -r daten.zip daten`, die Datei im
  Reiter *Files* herunterladen und auf dem PC als Ordner `daten/` neben `app.py` entpacken (bei gestopptem Server).
  Benutzer, Passwörter, Noten und Mappen sind dann übernommen.
- **Sicherung:** Den Ordner `daten/` regelmäßig auf eine externe Platte oder in eine Cloud kopieren.

## Eigener Server mit Linux (empfohlen für einen alten PC)

➡️ **Ausführliche Schritt-für-Schritt-Anleitung** inkl. Installation von Ubuntu und Fernzugriff: [docs/SERVER-EINRICHTEN.md](docs/SERVER-EINRICHTEN.md)

Für **Ubuntu Server LTS** und **Debian** geschrieben. Ein alter PC mit 2 GB RAM reicht; eine SSD ist empfehlenswert.

**1. Ubuntu Server installieren**
- Ubuntu Server von <https://ubuntu.com/download/server> mit dem *Raspberry Pi Imager*, *balenaEtcher* oder *Rufus*
  auf einen USB-Stick schreiben und den PC davon starten.
- Bei der Installation **„Install OpenSSH server“** anhaken; dann bedienst du den Server bequem von deinem PC aus:
  `ssh <benutzer>@<ip-des-servers>` (Windows-Terminal/PowerShell).
- Im BIOS, falls vorhanden, „Restore on AC Power Loss“ auf *Power On* stellen. Den Server per Kabel ans Netz hängen.

**2. Notenarchiv installieren** (am Server bzw. per SSH):

```bash
sudo apt install -y git
git clone https://github.com/martinseebauer01-create/musicdatabase.git notenarchiv
bash notenarchiv/linux/installieren.sh
```

Bei einem privaten Repository fragt `git clone` nach GitHub-Benutzername und einem *Personal Access Token*
(GitHub → Settings → Developer settings → Tokens) statt des Passworts.

Das Skript installiert Python, die deutsche Texterkennung und automatische Sicherheitsupdates, richtet den Dienst
`notenarchiv` ein (startet beim Hochfahren, nach Abstürzen neu) und eine tägliche Sicherung um 03:00 Uhr.
Am Ende zeigt es die Adresse für Browser und Tablets an, z. B. `http://192.168.1.50:5000`.

**3. Daten von PythonAnywhere übernehmen** (optional): dort `cd ~/musicdatabase && zip -r daten.zip daten`,
`daten.zip` im Reiter *Files* herunterladen, auf den Server kopieren (`scp daten.zip <benutzer>@<ip>:`) und

```bash
bash notenarchiv/linux/wiederherstellen.sh ~/daten.zip
```

**Im Alltag**

| Aufgabe | Befehl |
|---|---|
| Neue Version einspielen (mit Sicherung vorher) | `bash notenarchiv/linux/aktualisieren.sh` |
| Sicherung von Hand | `bash notenarchiv/linux/sichern.sh` |
| Sicherungsstände anzeigen | `bash notenarchiv/linux/wiederherstellen.sh` |
| Sicherung zurückspielen (neuester Stand / bestimmter Stand) | `bash notenarchiv/linux/wiederherstellen.sh latest` / `… <Stand-ID>` |
| Sicherungs-Passwort anzeigen (gut aufbewahren!) | `cat ~/.config/notenarchiv/sicherung-passwort` |
| Läuft es? / Protokoll | `systemctl status notenarchiv` / `journalctl -u notenarchiv -f` |
| Neu starten | `sudo systemctl restart notenarchiv` |

**Wie gesichert wird:** Jede Nacht um 03:00 mit *restic* nach `~/notenarchiv-sicherungen/restic`. Gespeichert wird
nur, was sich seit dem letzten Mal geändert hat, verschlüsselt. Es bleiben die Stände der letzten 14 Tage, 8 Wochen
und 12 Monate, und alle zusammen brauchen kaum mehr Platz als eine einzige Kopie des Archivs. Sonntags wird ein Teil
der Sicherung probehalber gelesen; Fehler zeigt der Reiter **Server** rot an.

> ⚠️ **Das Sicherungs-Passwort** (`cat ~/.config/notenarchiv/sicherung-passwort`) einmal anzeigen und außerhalb des
> Servers aufbewahren (Passwort-Manager oder Papier im Notenarchiv-Schrank). Ohne Passwort lassen sich die Sicherungen
> nicht öffnen – auch nicht nach einem Plattendefekt.

Die Sicherung liegt auf derselben Platte wie das Archiv. Sie schützt vor versehentlichem Löschen und kaputten Daten,
nicht aber vor einem Plattendefekt, Diebstahl oder Brand – dafür regelmäßig zusätzlich auf eine externe Platte sichern.

## Daten

Alles liegt im Ordner `daten/` (wird von Git ignoriert):

- `noten.db` – SQLite-Datenbank (Benutzer, Stücke, Stimmen, Mappen, Freigaben)
- `pdfs/` – die hochgeladenen PDF-Dateien
- `musicxml/` – die erkannten bzw. hochgeladenen MusicXML-Dateien
- `secret.key` – Schlüssel für die Anmelde-Sitzungen

Zum Sichern einfach den Ordner `daten/` kopieren. Mit der Umgebungsvariable `NOTENARCHIV_DATEN` kann ein anderer Speicherort gewählt werden.
