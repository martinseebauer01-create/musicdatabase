# 𝄞 Notenarchiv

Web-App für Musikkapellen: Noten als PDF einlesen, automatisch Titel, Stimme, Komponist und
Arrangeur aus dem Notenkopf auslesen, in einer Datenbank speichern und über **Mappen** an die
Musikanten verteilen – jeder sieht nur seine eigene Stimme.

## Rollen

| Rolle | Darf |
|---|---|
| **Administrator** | Benutzer anlegen, Rollen vergeben, Passwörter zurücksetzen – plus alles, was der Archivar darf |
| **Archivar** | PDFs einlesen, erkannte Daten prüfen und bearbeiten, Noten herunterladen/exportieren, Mappen zusammenstellen und für Musikanten freigeben, Musikanten ihre Stimmen zuordnen |
| **Musikant** | hat ein oder mehrere Instrumente (z. B. Posaune); sieht in freigegebenen Mappen nur Stimmen dieser Instrumente, wählt seine (1./2./3. Posaune …) – die Wahl bleibt je Stück gespeichert |

## Ablauf

1. **Noten einlesen** – eine oder viele PDFs per Drag & Drop hochladen.
2. **Prüfen** – die automatisch erkannten Angaben in einer Tabelle kontrollieren und übernehmen.
   Gleicher Titel = gleiches Stück: alle Stimmen werden unter einem Stück zusammengefasst.
   **Ganze Stimmensätze** (eine PDF mit allen Stimmen eines Stücks) werden automatisch an den
   Stimmenanfängen aufgetrennt; alle Stimmen bekommen Titel, Komponist und Arrangeur des Stücks.
   Über **Aufteilen** lassen sich die Seitenbereiche korrigieren oder gescannte Sammel-PDFs von Hand aufteilen.
3. **Musikanten** – jedem Musikanten seine Instrumente geben (z. B. „Posaune“).
   In der **Mappe** kann man bei der Freigabe jedem Musikanten zusätzlich eine Stimme zuweisen
   (z. B. „1. Posaune“ oder „2. Tenorhorn“) – die wird ihm in allen Stücken der Mappe angezeigt.
4. **Mappen** – Stücke, die die Kapelle gerade spielt, in eine Mappe legen, sortieren und für Musikanten freigeben.

**Doppelte Stimmen:** Wird eine Stimme eingelesen, die es im Stück schon gibt, zeigt „Prüfen“ den Hinweis
„bereits vorhanden“, beide Fassungen nebeneinander und die Wahl *alte behalten / neue behalten / beide behalten*.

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
