# 𝄞 Notenarchiv

Web-App für Musikkapellen: Noten als PDF einlesen, automatisch Titel, Stimme, Komponist und
Arrangeur aus dem Notenkopf auslesen, in einer Datenbank speichern und über **Mappen** an die
Musikanten verteilen – jeder sieht nur seine eigene Stimme.

## Rollen

| Rolle | Darf |
|---|---|
| **Administrator** | Benutzer anlegen, Rollen vergeben, Passwörter zurücksetzen – plus alles, was der Archivar darf |
| **Archivar** | PDFs einlesen, erkannte Daten prüfen und bearbeiten, Noten herunterladen/exportieren, Mappen zusammenstellen und für Musikanten freigeben, Musikanten ihre Stimmen zuordnen |
| **Musikant** | sieht nur die für ihn freigegebenen Mappen und darin nur seine Stimme(n); Ansehen und Download (auch als ZIP) |

## Ablauf

1. **Noten einlesen** – eine oder viele PDFs per Drag & Drop hochladen.
2. **Prüfen** – die automatisch erkannten Angaben in einer Tabelle kontrollieren und übernehmen.
   Gleicher Titel = gleiches Stück: alle Stimmen werden unter einem Stück zusammengefasst.
   **Ganze Stimmensätze** (eine PDF mit allen Stimmen eines Stücks) werden automatisch an den
   Stimmenanfängen aufgetrennt; alle Stimmen bekommen Titel, Komponist und Arrangeur des Stücks.
   Über **Aufteilen** lassen sich die Seitenbereiche korrigieren oder gescannte Sammel-PDFs von Hand aufteilen.
3. **Musikanten** – jedem Musikanten seine Stimme(n) zuordnen (z. B. „1. Trompete“).
4. **Mappen** – Stücke, die die Kapelle gerade spielt, in eine Mappe legen, sortieren und für Musikanten freigeben.

## Header-Erkennung

`pdf_header.py` liest den Text der ersten Seite samt Position und Schriftgröße:

- **Stimme**: Instrumentenbezeichnung wie „1. Trompete in B“, „Flügelhorn 2“, „II. Posaune“, „Es-Klarinette“ (wird vereinheitlicht)
- **Komponist / Arrangeur**: beschriftete Angaben („Musik:“, „Arr.:“, „bearb. von“) oder rechtsbündiger Text
- **Titel**: größte Schrift im Kopfbereich
- Fehlendes wird aus dem Dateinamen ergänzt, z. B. `Böhmischer Traum - 1. Flügelhorn.pdf`

Funktioniert mit PDFs aus Notensatzprogrammen (MuseScore, Sibelius, Finale, Dorico, Capella …).
**Gescannte Noten** (reines Bild) enthalten keinen Text – dafür wäre eine Texterkennung (OCR, z. B. Tesseract) nötig;
bis dahin werden die Angaben beim Prüfen von Hand eingetragen.

Test eines einzelnen PDFs: `python pdf_header.py datei.pdf`

## Starten (Windows)

Voraussetzung: Python 3.10 oder neuer.

```powershell
pip install -r requirements.txt
python app.py
```

oder einfach `start.bat` doppelklicken. Dann <http://localhost:5000> öffnen. Beim ersten Aufruf wird der Administrator angelegt.

Damit andere Geräte im Netzwerk (z. B. Handys der Musikanten) zugreifen können: `HOST=0.0.0.0` setzen.
Für den Betrieb im Internet einen richtigen Webserver (z. B. `waitress` oder `gunicorn`) hinter HTTPS verwenden.

## Daten

Alles liegt im Ordner `daten/` (wird von Git ignoriert):

- `noten.db` – SQLite-Datenbank (Benutzer, Stücke, Stimmen, Mappen, Freigaben)
- `pdfs/` – die hochgeladenen PDF-Dateien
- `secret.key` – Schlüssel für die Anmelde-Sitzungen

Zum Sichern einfach den Ordner `daten/` kopieren. Mit der Umgebungsvariable `NOTENARCHIV_DATEN` kann ein anderer Speicherort gewählt werden.
