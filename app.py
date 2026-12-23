"""Notenarchiv – digitale Notenverwaltung für Musikkapellen.

Rollen:
  admin     – legt Benutzer an, vergibt Rollen; hat zusätzlich alle Archivar-Rechte
  archivar  – liest Noten ein (PDF), bearbeitet Daten, verwaltet Mappen und Freigaben
  musikant  – sieht nur seine eigenen Stimmen in den für ihn freigegebenen Mappen,
              dazu die Stimmen seines Registers (gleiches Instrument) zum Einspringen
"""
import csv
import io
import json
import unicodedata
import os
import re
import secrets
import sqlite3
import hashlib
import uuid
import threading
import time
import zipfile
from datetime import datetime
from functools import wraps

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, send_file, session, url_for)
from flask_login import (LoginManager, UserMixin, current_user, login_required,
                         login_user, logout_user)
from werkzeug.security import check_password_hash, generate_password_hash

from pypdf import PdfReader, PdfWriter

import mail_import
import omr_noten
import zeilen_abgleich
import ausrichten
import zustand
from pdf_header import (FAMILIEN_NAMEN, analysiere_sammel_pdf, gleiche_stimme,
                        instrument_familie, normalisiere_stimme, stimme_schluessel,
                        titel_schluessel)

BASIS = os.path.dirname(os.path.abspath(__file__))
DATEN = os.environ.get("NOTENARCHIV_DATEN", os.path.join(BASIS, "daten"))
PDF_ORDNER = os.path.join(DATEN, "pdfs")
DB_PFAD = os.path.join(DATEN, "noten.db")
os.makedirs(PDF_ORDNER, exist_ok=True)
MXL_ORDNER = os.path.join(DATEN, "musicxml")      # per Notenerkennung erzeugte MusicXML-Dateien
os.makedirs(MXL_ORDNER, exist_ok=True)


def _geheimschluessel():
    pfad = os.path.join(DATEN, "secret.key")
    if not os.path.exists(pfad):
        with open(pfad, "w") as f:
            f.write(secrets.token_hex(32))
    with open(pfad) as f:
        return f.read().strip()


app = Flask(__name__)
app.config.update(SECRET_KEY=_geheimschluessel(), MAX_CONTENT_LENGTH=500 * 1024 * 1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

ROLLEN = {"admin": "Administrator", "archivar": "Archivar", "kapellmeister": "Kapellmeister",
          "obmann": "Obmann/Organisation", "musikant": "Musikant"}
SPIELER_ROLLEN = ("musikant", "obmann")     # spielen selbst mit: eigene Noten, Notizen, Live-Anwesenheit

SCHEMA = """
CREATE TABLE IF NOT EXISTS benutzer(
  id INTEGER PRIMARY KEY,
  benutzername TEXT UNIQUE NOT NULL COLLATE NOCASE,
  name TEXT,
  passwort TEXT NOT NULL,
  rolle TEXT NOT NULL CHECK(rolle IN ('admin','archivar','kapellmeister','obmann','musikant')),
  aktiv INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS benutzer_stimmen(
  benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
  stimme TEXT NOT NULL,
  PRIMARY KEY(benutzer_id, stimme));
CREATE TABLE IF NOT EXISTS stuecke(
  id INTEGER PRIMARY KEY,
  titel TEXT NOT NULL,
  komponist TEXT DEFAULT '',
  arrangeur TEXT DEFAULT '',
  notiz TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS stimmen(
  id INTEGER PRIMARY KEY,
  stueck_id INTEGER NOT NULL REFERENCES stuecke(id) ON DELETE CASCADE,
  stimme TEXT NOT NULL DEFAULT '',
  datei TEXT NOT NULL,
  originalname TEXT,
  rohtext TEXT,
  quelle TEXT,
  geprueft INTEGER NOT NULL DEFAULT 0,
  hochgeladen TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS mappen(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  beschreibung TEXT DEFAULT '',
  erstellt TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS mappe_stuecke(
  mappe_id INTEGER NOT NULL REFERENCES mappen(id) ON DELETE CASCADE,
  stueck_id INTEGER NOT NULL REFERENCES stuecke(id) ON DELETE CASCADE,
  position INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(mappe_id, stueck_id));
CREATE TABLE IF NOT EXISTS benutzer_instrumente(
  benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
  instrument TEXT NOT NULL,
  PRIMARY KEY(benutzer_id, instrument));
CREATE TABLE IF NOT EXISTS stimmen_wahl(
  benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
  stueck_id INTEGER NOT NULL REFERENCES stuecke(id) ON DELETE CASCADE,
  stimme_id INTEGER REFERENCES stimmen(id) ON DELETE SET NULL,
  stimme_name TEXT,
  gewaehlt TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(benutzer_id, stueck_id));
CREATE TABLE IF NOT EXISTS instrumente(
  name TEXT PRIMARY KEY COLLATE NOCASE,
  position INTEGER NOT NULL DEFAULT 0,
  suchwoerter TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS stueck_besetzung(
  stueck_id INTEGER NOT NULL REFERENCES stuecke(id) ON DELETE CASCADE,
  benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
  stimme TEXT NOT NULL,
  PRIMARY KEY(stueck_id, benutzer_id));
CREATE TABLE IF NOT EXISTS auftritt(
  id INTEGER PRIMARY KEY CHECK(id = 1),
  aktiv INTEGER NOT NULL DEFAULT 0,
  mappe_id INTEGER REFERENCES mappen(id) ON DELETE SET NULL,
  stueck_id INTEGER REFERENCES stuecke(id) ON DELETE SET NULL,
  version INTEGER NOT NULL DEFAULT 0,
  geaendert TEXT);
INSERT OR IGNORE INTO auftritt(id) VALUES(1);
CREATE TABLE IF NOT EXISTS einstellungen(
  schluessel TEXT PRIMARY KEY,
  wert TEXT);
CREATE TABLE IF NOT EXISTS mail_protokoll(
  id INTEGER PRIMARY KEY,
  zeit TEXT DEFAULT CURRENT_TIMESTAMP,
  ok INTEGER NOT NULL DEFAULT 1,
  text TEXT);
CREATE TABLE IF NOT EXISTS mappe_freigaben(
  mappe_id INTEGER NOT NULL REFERENCES mappen(id) ON DELETE CASCADE,
  benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
  PRIMARY KEY(mappe_id, benutzer_id));
CREATE TABLE IF NOT EXISTS auftritt_vertretung(
  benutzer_id INTEGER PRIMARY KEY REFERENCES benutzer(id) ON DELETE CASCADE,
  fuer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS termine(
  id INTEGER PRIMARY KEY,
  titel TEXT NOT NULL,
  art TEXT NOT NULL DEFAULT 'probe',
  beginn TEXT NOT NULL,
  ende TEXT DEFAULT '',
  ort TEXT DEFAULT '',
  beschreibung TEXT DEFAULT '',
  erstellt_von INTEGER REFERENCES benutzer(id) ON DELETE SET NULL,
  erstellt TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS termin_antworten(
  termin_id INTEGER NOT NULL REFERENCES termine(id) ON DELETE CASCADE,
  benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK(status IN ('ja','nein')),
  bemerkung TEXT DEFAULT '',
  zeit TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(termin_id, benutzer_id));
CREATE TABLE IF NOT EXISTS notizen(
  benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
  stimme_id INTEGER NOT NULL REFERENCES stimmen(id) ON DELETE CASCADE,
  seite INTEGER NOT NULL,
  striche TEXT NOT NULL,
  zeit REAL NOT NULL,
  PRIMARY KEY(benutzer_id, stimme_id, seite));
"""


# --------------------------------------------------------------------------- Datenbank

def db():
    if "db" not in g:
        con = sqlite3.connect(DB_PFAD)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.create_function("tkey", 1, titel_schluessel)
        g.db = con
    return g.db


@app.teardown_appcontext
def _db_schliessen(_exc):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def db_init():
    con = sqlite3.connect(DB_PFAD)
    con.executescript(SCHEMA)
    # Rollen "kapellmeister" und "obmann" in ältere Datenbanken aufnehmen (CHECK-Bedingung der Tabelle erneuern)
    sql = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='benutzer'").fetchone()[0]
    if "obmann" not in sql:
        neu = re.sub(r"CHECK\(rolle IN \([^)]*\)\)",
                     "CHECK(rolle IN ('admin','archivar','kapellmeister','obmann','musikant'))", sql)
        con.execute("PRAGMA foreign_keys = OFF")
        con.executescript(f"""
            BEGIN;
            {re.sub(r'^CREATE TABLE\s+(IF NOT EXISTS\s+)?["`\[]?benutzer["`\]]?', "CREATE TABLE benutzer_neu", neu, count=1)};
            INSERT INTO benutzer_neu SELECT * FROM benutzer;
            DROP TABLE benutzer;
            ALTER TABLE benutzer_neu RENAME TO benutzer;
            COMMIT;""")
        con.execute("PRAGMA foreign_keys = ON")
    # Erweiterungen älterer Datenbanken: Herkunft aus Sammel-PDFs
    spalten = {r[1] for r in con.execute("PRAGMA table_info(stimmen)")}
    if "quelldatei" not in spalten:
        con.execute("ALTER TABLE stimmen ADD COLUMN quelldatei TEXT")   # ungeteilte Original-PDF
    if "seiten" not in spalten:
        con.execute("ALTER TABLE stimmen ADD COLUMN seiten TEXT")       # z.B. "3-4"
    # Notenerkennung: MusicXML neben der PDF; alle vorhandenen Stimmen kommen in die Warteschlange
    if "musicxml" not in spalten:
        con.execute("ALTER TABLE stimmen ADD COLUMN musicxml TEXT")
    if "musicxml_pruefung" not in spalten:   # '' offen | ok | abweichend  (MusicXML mit der PDF verglichen)
        con.execute("ALTER TABLE stimmen ADD COLUMN musicxml_pruefung TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE stimmen ADD COLUMN musicxml_notiz TEXT NOT NULL DEFAULT ''")
    if "musicxml_original" not in spalten:   # erkannte Fassung vor Korrekturen im Browser (zum Wiederherstellen)
        con.execute("ALTER TABLE stimmen ADD COLUMN musicxml_original TEXT")
    if "musicxml_zeilen" not in spalten:     # Zeilenabgleich mit dem Scan (JSON, gilt für die Datei in "datei")
        con.execute("ALTER TABLE stimmen ADD COLUMN musicxml_zeilen TEXT")
    if "omr_status" not in spalten:   # wartet | laeuft | fertig | fehler | manuell
        con.execute("ALTER TABLE stimmen ADD COLUMN omr_status TEXT NOT NULL DEFAULT 'wartet'")
    if "omr_meldung" not in spalten:
        con.execute("ALTER TABLE stimmen ADD COLUMN omr_meldung TEXT DEFAULT ''")
    # Junior-Stimmen einheitlich schreiben ("Klarinette in B (Junior)" -> "Junior-Klarinette in B")
    for tabelle, spalte in (("stimmen", "stimme"), ("stimmen_wahl", "stimme_name")):
        try:
            for rid, name in con.execute(f"SELECT rowid, {spalte} FROM {tabelle} WHERE {spalte} LIKE '%junior%'").fetchall():
                neu = normalisiere_stimme(name)
                if neu != name:
                    con.execute(f"UPDATE {tabelle} SET {spalte}=? WHERE rowid=?", (neu, rid))
        except sqlite3.OperationalError:
            pass                      # Tabelle gibt es in sehr alten Datenbanken noch nicht
    if "sortierung" not in {r[1] for r in con.execute("PRAGMA table_info(mappen)")}:
        con.execute("ALTER TABLE mappen ADD COLUMN sortierung TEXT DEFAULT 'alphabet'")  # oder 'eigene'
    freigabe_spalten = {r[1] for r in con.execute("PRAGMA table_info(mappe_freigaben)")}
    if "stimme" not in freigabe_spalten:
        con.execute("ALTER TABLE mappe_freigaben ADD COLUMN stimme TEXT")   # z.B. "1. Posaune"
    if "eigene_stimme" not in freigabe_spalten:   # vom Musikanten selbst gewählt (Stimmen tauschen)
        con.execute("ALTER TABLE mappe_freigaben ADD COLUMN eigene_stimme TEXT")
    # Papierkorb: gelöschte Stücke bleiben erhalten, bis der Admin sie endgültig löscht
    stueck_spalten = {r[1] for r in con.execute("PRAGMA table_info(stuecke)")}
    for spalte in ("gesamt_datei", "gesamt_schluessel"):        # gespeicherte sortierte PDF aller Stimmen
        if spalte not in stueck_spalten:
            con.execute(f"ALTER TABLE stuecke ADD COLUMN {spalte} TEXT")
    for spalte in ("geloescht", "geloescht_von", "geloescht_mappen"):
        if spalte not in stueck_spalten:
            con.execute(f"ALTER TABLE stuecke ADD COLUMN {spalte} TEXT")
    if "geloescht_aus" not in stueck_spalten:     # einzelne Stimme: aus welchem Stück sie kam
        con.execute("ALTER TABLE stuecke ADD COLUMN geloescht_aus INTEGER")
    # Neue Benutzer und vom Admin gesetzte Passwörter: beim ersten Anmelden eigenes Passwort vergeben
    if "passwort_aendern" not in {r[1] for r in con.execute("PRAGMA table_info(benutzer)")}:
        con.execute("ALTER TABLE benutzer ADD COLUMN passwort_aendern INTEGER NOT NULL DEFAULT 0")
    # Instrumentenliste (vom Admin änderbar) mit der eingebauten Partiturordnung füllen
    if not con.execute("SELECT 1 FROM instrumente LIMIT 1").fetchone():
        con.executemany("INSERT INTO instrumente(name, position) VALUES(?,?)",
                        [(n, (i + 1) * 10) for i, n in enumerate(FAMILIEN_NAMEN)])
    # Frühere feste Stimmen-Zuordnungen der Musikanten in Instrument-Tags umwandeln
    if not con.execute("SELECT 1 FROM benutzer_instrumente LIMIT 1").fetchone():
        for uid, stimme in con.execute("SELECT benutzer_id, stimme FROM benutzer_stimmen").fetchall():
            familie = instrument_familie(stimme)
            if familie:
                con.execute("INSERT OR IGNORE INTO benutzer_instrumente VALUES(?,?)", (uid, familie))
    con.commit()
    con.close()


db_init()


def eins(sql, *args):
    return db().execute(sql, args).fetchone()


def alle(sql, *args):
    return db().execute(sql, args).fetchall()


# --------------------------------------------------------------------------- Login & Rechte

login_manager = LoginManager(app)
login_manager.login_view = "anmelden"
login_manager.login_message = "Bitte melde dich an."


class Benutzer(UserMixin):
    def __init__(self, row):
        self.id = row["id"]
        self.benutzername = row["benutzername"]
        self.name = row["name"] or row["benutzername"]
        self.rolle = row["rolle"]
        self.passwort_aendern = bool(row["passwort_aendern"])

    @property
    def ist_admin(self):
        return self.rolle == "admin"

    @property
    def ist_archivar(self):
        return self.rolle in ("admin", "archivar")

    @property
    def ist_kapellmeister(self):
        return self.rolle == "kapellmeister"

    @property
    def spielt(self):
        """Musikant oder Obmann: hat eigene Noten, Notizen, zählt bei der Anwesenheit."""
        return self.rolle in SPIELER_ROLLEN

    @property
    def darf_termine(self):
        """Termine anlegen, ändern, löschen."""
        return self.rolle in ("admin", "kapellmeister", "obmann")

    @property
    def sieht_alle_stimmen(self):
        """Archivar und Kapellmeister dürfen alle Stimmen sehen."""
        return self.rolle in ("admin", "archivar", "kapellmeister")

    def instrumente(self):
        return benutzer_instrumente(self.id)


@login_manager.user_loader
def _benutzer_laden(uid):
    row = eins("SELECT * FROM benutzer WHERE id=? AND aktiv=1", uid)
    return Benutzer(row) if row else None


def rolle(*rollen):
    def deko(f):
        @wraps(f)
        @login_required
        def inner(*a, **kw):
            if current_user.rolle not in rollen:
                abort(403)
            return f(*a, **kw)
        return inner
    return deko


archivar_noetig = rolle("admin", "archivar")
admin_noetig = rolle("admin")
kapellmeister_noetig = rolle("admin", "archivar", "kapellmeister")


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals.update(csrf_token=csrf_token, ROLLEN=ROLLEN)


@app.context_processor
def _kontext():
    offen = 0
    if current_user.is_authenticated and current_user.ist_archivar:
        offen = eins("""SELECT COUNT(*) n FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                        WHERE s.geprueft=0 AND st.geloescht IS NULL""")["n"]
        if funktion("omr"):
            offen += musicxml_offen_anzahl()
    server = None
    if current_user.is_authenticated and current_user.ist_admin and request.endpoint != "server_zustand":
        try:   # Ampel für die Navigation, höchstens einmal pro Minute neu berechnet
            server = zustand.zwischengespeichert("gesamt", 60, server_pruefen)[1]
        except Exception:
            server = None
    termine_offen = 0
    if current_user.is_authenticated and funktion("termine") and current_user.rolle in TERMIN_ROLLEN:
        termine_offen = eins("""SELECT COUNT(*) n FROM termine t WHERE t.beginn >= ? AND NOT EXISTS(
                                  SELECT 1 FROM termin_antworten a WHERE a.termin_id=t.id AND a.benutzer_id=?)""",
                             datetime.now().strftime("%Y-%m-%dT%H:%M"), current_user.id)["n"]
    return {"offen_zu_pruefen": offen, "server": server, "termine_offen": termine_offen,
            "auftritt": auftritt_stand() if current_user.is_authenticated and funktion("live") else None,
            **_funktionen_fuer_vorlagen()}


def auftritt_stand():
    """Aktueller Auftritt: welches Stück der Kapellmeister gerade spielen lässt."""
    a = eins("""SELECT a.*, st.titel FROM auftritt a LEFT JOIN stuecke st ON st.id=a.stueck_id WHERE a.id=1""")
    return a if a and a["aktiv"] and a["stueck_id"] else None


@app.before_request
def _vorab():
    if request.endpoint in ("static", "service_worker", "manifest"):
        return
    if request.method == "POST":
        token = request.form.get("csrf", "") or request.headers.get("X-CSRF", "")
        if not token or not secrets.compare_digest(token, session.get("csrf", "")):
            abort(400, "Ungültiges Formular – bitte Seite neu laden.")
    if request.endpoint != "einrichten" and eins("SELECT COUNT(*) n FROM benutzer")["n"] == 0:
        return redirect(url_for("einrichten"))
    if (current_user.is_authenticated and current_user.passwort_aendern
            and request.endpoint not in ("passwort", "abmelden")):
        if request.endpoint in ("auftritt_status", "offline_daten", "notiz_speichern", "auftritt_vertreten"):
            abort(403)
        flash("Bitte vergib zuerst ein eigenes Passwort.", "fehler")
        return redirect(url_for("passwort"))


@app.route("/einrichten", methods=["GET", "POST"])
def einrichten():
    if eins("SELECT COUNT(*) n FROM benutzer")["n"] > 0:
        return redirect(url_for("start"))
    if request.method == "POST":
        bn = request.form.get("benutzername", "").strip()
        pw = request.form.get("passwort", "")
        if not bn or len(pw) < 8:
            flash("Benutzername angeben und Passwort mit mindestens 8 Zeichen wählen.", "fehler")
        elif pw != request.form.get("passwort2"):
            flash("Die Passwörter stimmen nicht überein.", "fehler")
        else:
            db().execute("INSERT INTO benutzer(benutzername,name,passwort,rolle) VALUES(?,?,?,'admin')",
                         (bn, request.form.get("name", "").strip(), generate_password_hash(pw)))
            db().commit()
            flash("Administrator angelegt. Du kannst dich jetzt anmelden.", "ok")
            return redirect(url_for("anmelden"))
    return render_template("einrichten.html")


@app.route("/anmelden", methods=["GET", "POST"])
def anmelden():
    if current_user.is_authenticated:
        return redirect(url_for("start"))
    if request.method == "POST":
        row = eins("SELECT * FROM benutzer WHERE benutzername=? AND aktiv=1",
                   request.form.get("benutzername", "").strip())
        if row and check_password_hash(row["passwort"], request.form.get("passwort", "")):
            login_user(Benutzer(row))
            return redirect(url_for("start"))
        flash("Benutzername oder Passwort falsch.", "fehler")
    return render_template("anmelden.html")


@app.route("/abmelden", methods=["POST"])
@login_required
def abmelden():
    logout_user()
    # Die offline gespeicherten Noten löscht die Seite selbst vor dem Abmelden (base.html).
    # Kein Clear-Site-Data mehr: Chrome durchsucht dafür den ganzen Browser-Cache des Geräts –
    # auf Handys dauert das teils minutenlang, die Seite scheint dann zu hängen.
    return redirect(url_for("anmelden"))


@app.route("/passwort", methods=["GET", "POST"])
@login_required
def passwort():
    if request.method == "POST":
        row = eins("SELECT * FROM benutzer WHERE id=?", current_user.id)
        neu = request.form.get("neu", "")
        if not check_password_hash(row["passwort"], request.form.get("alt", "")):
            flash("Das aktuelle Passwort ist falsch.", "fehler")
        elif len(neu) < 8 or neu != request.form.get("neu2"):
            flash("Neues Passwort: mindestens 8 Zeichen und beide Eingaben gleich.", "fehler")
        else:
            if check_password_hash(row["passwort"], neu):
                flash("Das neue Passwort muss sich vom bisherigen unterscheiden.", "fehler")
                return render_template("passwort.html", pflicht=current_user.passwort_aendern)
            db().execute("UPDATE benutzer SET passwort=?, passwort_aendern=0 WHERE id=?",
                         (generate_password_hash(neu), current_user.id))
            db().commit()
            flash("Passwort geändert.", "ok")
            return redirect(url_for("start"))
    return render_template("passwort.html", pflicht=current_user.passwort_aendern)


@app.route("/")
@login_required
def start():
    if current_user.ist_archivar:
        return redirect(url_for("archiv"))
    return redirect(url_for("meine_noten"))


# --------------------------------------------------------------------------- Hilfsfunktionen

def stueck_finden_oder_anlegen(titel, komponist="", arrangeur=""):
    row = eins("SELECT * FROM stuecke WHERE tkey(titel)=? AND geloescht IS NULL", titel_schluessel(titel))
    if row:
        if (komponist and not row["komponist"]) or (arrangeur and not row["arrangeur"]):
            db().execute("UPDATE stuecke SET komponist=?, arrangeur=? WHERE id=?",
                         (row["komponist"] or komponist, row["arrangeur"] or arrangeur, row["id"]))
        return row["id"]
    return db().execute("INSERT INTO stuecke(titel,komponist,arrangeur) VALUES(?,?,?)",
                        (titel, komponist or "", arrangeur or "")).lastrowid


def leere_stuecke_entfernen():
    db().execute("DELETE FROM stuecke WHERE id NOT IN (SELECT stueck_id FROM stimmen)")


def dateien_loeschen_falls_unbenutzt(namen):
    """Löscht PDF-Dateien, auf die keine Stimme mehr verweist (weder als Datei noch als Quelle)."""
    for name in {n for n in namen if n}:
        if eins("SELECT 1 FROM stimmen WHERE datei=? OR quelldatei=?", name, name):
            continue
        pfad = os.path.join(PDF_ORDNER, os.path.basename(name))
        if os.path.exists(pfad):
            os.remove(pfad)
    musicxml_aufraeumen()


def musicxml_aufraeumen():
    """Löscht MusicXML-Dateien, die zu keiner Stimme mehr gehören."""
    benutzt = {r["musicxml"] for r in alle("SELECT musicxml FROM stimmen WHERE musicxml IS NOT NULL")} | \
              {r["musicxml_original"] for r in alle("SELECT musicxml_original FROM stimmen WHERE musicxml_original IS NOT NULL")}
    for name in os.listdir(MXL_ORDNER):
        if name not in benutzt and name.endswith((".mxl", ".musicxml")):
            try:
                os.remove(os.path.join(MXL_ORDNER, name))
            except OSError:
                pass


def seitenzahl(name):
    try:
        return len(PdfReader(os.path.join(PDF_ORDNER, name)).pages)
    except Exception:
        return 0


def pdf_teil_speichern(quelle, von, bis):
    """Schreibt die Seiten von..bis (1-basiert) der Quell-PDF in eine neue Datei, gibt den Namen zurück."""
    reader = PdfReader(os.path.join(PDF_ORDNER, quelle))
    writer = PdfWriter()
    for i in range(von - 1, bis):
        writer.add_page(reader.pages[i])
    name = uuid.uuid4().hex + ".pdf"
    with open(os.path.join(PDF_ORDNER, name), "wb") as f:
        writer.write(f)
    return name


def stimme_speichern(stimme_id, titel, komponist, arrangeur, stimme):
    """Speichert die Daten einer Stimme. Ändert sich der Titel, wird die Stimme dem
    passenden Stück zugeordnet (oder ein neues Stück angelegt)."""
    row = eins("SELECT s.*, st.titel FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id WHERE s.id=?", stimme_id)
    if not row:
        return
    titel = titel.strip() or row["titel"]
    alt = row["stueck_id"]
    if titel_schluessel(titel) == titel_schluessel(row["titel"]):
        db().execute("UPDATE stuecke SET titel=?, komponist=?, arrangeur=? WHERE id=?",
                     (titel, komponist, arrangeur, alt))
        ziel = alt
    else:
        vorhanden = eins("SELECT id FROM stuecke WHERE tkey(titel)=? AND id<>? AND geloescht IS NULL",
                         titel_schluessel(titel), alt)
        if vorhanden:
            ziel = vorhanden["id"]
            if komponist or arrangeur:
                db().execute("UPDATE stuecke SET komponist=COALESCE(NULLIF(?,''),komponist), "
                             "arrangeur=COALESCE(NULLIF(?,''),arrangeur) WHERE id=?", (komponist, arrangeur, ziel))
        elif eins("SELECT COUNT(*) n FROM stimmen WHERE stueck_id=?", alt)["n"] == 1:
            db().execute("UPDATE stuecke SET titel=?, komponist=?, arrangeur=? WHERE id=?",
                         (titel, komponist, arrangeur, alt))
            ziel = alt
        else:
            ziel = db().execute("INSERT INTO stuecke(titel,komponist,arrangeur) VALUES(?,?,?)",
                                (titel, komponist, arrangeur)).lastrowid
    db().execute("UPDATE stimmen SET stueck_id=?, stimme=?, geprueft=1 WHERE id=?",
                 (ziel, normalisiere_stimme(stimme), stimme_id))
    leere_stuecke_entfernen()


def _instrumente_laden():
    if "instrumente" not in g:
        rows = alle("SELECT * FROM instrumente ORDER BY position, name")
        namen = [r["name"] for r in rows]
        # eigene Instrumente (nicht eingebaut) und Suchwörter: längste Wörter zuerst prüfen
        suche = []
        for r in rows:
            woerter = [w.strip() for w in (r["suchwoerter"] or "").split(",") if w.strip()]
            if r["name"] not in FAMILIEN_NAMEN:
                woerter.append(r["name"])
            suche += [(w.casefold(), r["name"]) for w in woerter]
        suche.sort(key=lambda x: -len(x[0]))
        g.instrumente = (namen, suche)
    return g.instrumente


def instrument_liste():
    """Alle Instrumente in Partiturordnung (vom Admin verwaltet)."""
    return _instrumente_laden()[0]


def familie(stimme):
    """Instrument einer Stimme: "2. Posaune in C" -> "Posaune"; "" wenn unbekannt."""
    if not stimme:
        return ""
    namen, suche = _instrumente_laden()
    text = stimme.casefold()
    for wort, name in suche:
        if re.search(r"(?<!\w)" + re.escape(wort), text):
            return name
    f = instrument_familie(stimme)
    return f if f in namen else ""


def eigene_stimme(*texte):
    """Erkennt eigene Instrumente des Admins (z.B. "Steirische Harmonika") im Kopftext oder
    Dateinamen, die die eingebaute Erkennung nicht kennt. "2. Steirische Harmonika" -> mit Nummer."""
    _namen, suche = _instrumente_laden()
    for text in texte:
        t = (text or "").casefold()
        for wort, name in suche:
            m = re.search(r"(?:(\d)\s*\.?\s*)?(?<!\w)" + re.escape(wort), t)
            if m:
                return f"{m.group(1)}. {name}" if m.group(1) else name
    return ""


def sortierschluessel(stimme):
    """Partiturordnung der Instrumente, dann 1., 2., 3. …, dann Tonart/Zusatz."""
    namen = instrument_liste()
    f = familie(stimme)
    rang = namen.index(f) if f in namen else len(namen)
    junior = 1 if "junior" in (stimme or "").casefold() else 0    # Junior-Stimmen nach den normalen
    return (0 if stimme else 1, rang, junior, _nummer(stimme), (stimme or "").casefold())


def ist_partitur(stimme):
    return familie(stimme) == "Direktion" or "partitur" in (stimme or "").casefold()


def bekannte_stimmen():
    namen = {r["stimme"] for r in alle("""SELECT DISTINCT s.stimme FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                                          WHERE s.stimme<>'' AND st.geloescht IS NULL""")}
    return sorted(namen, key=sortierschluessel)


def sortiert(stimmen):
    """Stimmen in fester Partiturordnung: Flöte, Klarinette, Saxophon, … und darin 1., 2., 3."""
    return sorted(stimmen, key=lambda r: sortierschluessel(r["stimme"]))


def stimmen_je_stueck(sql, *args):
    ergebnis = {}
    for s in alle(sql, *args):
        ergebnis.setdefault(s["stueck_id"], []).append(s)
    return {k: sortiert(v) for k, v in ergebnis.items()}


def doppelte_stimmen(stueck_id):
    """Stimmennamen, die in einem Stück mehrfach vorkommen (z.B. nach doppeltem Einlesen)."""
    zaehler = {}
    for r in alle("SELECT stimme FROM stimmen WHERE stueck_id=? AND stimme<>''", stueck_id):
        zaehler.setdefault(stimme_schluessel(r["stimme"]), []).append(r["stimme"])
    return sorted((v[0] for v in zaehler.values() if len(v) > 1), key=sortierschluessel)


def benutzer_instrumente(uid):
    tags = [r["instrument"] for r in alle("SELECT instrument FROM benutzer_instrumente WHERE benutzer_id=?", uid)]
    namen = instrument_liste()
    return sorted(tags, key=lambda t: namen.index(t) if t in namen else len(namen))


def _nummer(stimme):
    m = re.match(r"\s*(\d+)", stimme or "")
    return int(m.group(1)) if m else 0


def passt_zu(stimme, vorgabe):
    """Passt eine konkrete Stimme ("1. Posaune in C") zur Vorgabe ("1. Posaune")?"""
    junior = lambda t: "junior" in (t or "").casefold()
    return (familie(stimme) == familie(vorgabe)
            and _nummer(stimme) == _nummer(vorgabe) and junior(stimme) == junior(vorgabe))


def vorgabe_fuer(uid, stueck_id, mappe_id=None):
    """Festgelegte Stimme: erst die vom Archivar für dieses Stück eingetragene
    (z.B. Starparade -> 1. Posaune), sonst die Standard-Stimme der Mappe – die selbst gewählte
    des Musikanten (Stimmen getauscht) vor der des Archivars."""
    r = eins("SELECT stimme FROM stueck_besetzung WHERE benutzer_id=? AND stueck_id=?", uid, stueck_id)
    if r:
        return r["stimme"]
    wirksam = "COALESCE(NULLIF(f.eigene_stimme,''), NULLIF(f.stimme,''))"
    if mappe_id:
        r = eins(f"SELECT {wirksam} AS stimme FROM mappe_freigaben f WHERE f.benutzer_id=? AND f.mappe_id=? "
                 f"AND {wirksam} IS NOT NULL", uid, mappe_id)
    else:
        r = eins(f"""SELECT {wirksam} AS stimme FROM mappe_freigaben f JOIN mappe_stuecke ms ON ms.mappe_id=f.mappe_id
                     WHERE f.benutzer_id=? AND ms.stueck_id=? AND {wirksam} IS NOT NULL
                     ORDER BY f.mappe_id DESC LIMIT 1""", uid, stueck_id)
    return r["stimme"] if r else None


# Ist bei der Vorgabe keine Tonart angegeben ("1. Posaune"), wird diese Tonart zuerst genommen.
BEVORZUGTE_TONART = {"Posaune": "C"}


def _tonart(stimme):
    m = re.search(r"\bin (B|C|Es|F|As|D|G)\b", stimme or "")
    return m.group(1) if m else ""


def _treffer(kandidaten, vorgabe):
    if not vorgabe:
        return None
    if not _tonart(vorgabe):
        vorzug = lambda k: 0 if _tonart(k["stimme"]) == BEVORZUGTE_TONART.get(familie(k["stimme"])) else 1
        kandidaten = sorted(kandidaten, key=vorzug)        # stabil: sonst bleibt die Partiturordnung
    for liste in ([k for k in kandidaten if stimme_schluessel(k["stimme"]) == stimme_schluessel(vorgabe)],
                  [k for k in kandidaten if passt_zu(k["stimme"], vorgabe)],
                  [k for k in kandidaten if familie(k["stimme"]) == familie(vorgabe)]):
        if liste:
            return liste[0]
    return None


def kandidaten_fuer(uid, stueck_id, instrumente=None):
    tags = set(instrumente if instrumente is not None else benutzer_instrumente(uid))
    return sortiert([r for r in alle("SELECT * FROM stimmen WHERE stueck_id=?", stueck_id)
                     if r["stimme"] and familie(r["stimme"]) in tags])


def festgelegte_stimme(uid, stueck_id, mappe_id=None, instrumente=None, kandidaten=None):
    """Die vom Archivar vorgesehene Stimme (für Ansicht und Druck), sonst die erste passende."""
    kandidaten = kandidaten if kandidaten is not None else kandidaten_fuer(uid, stueck_id, instrumente)
    if not kandidaten:
        return None
    return _treffer(kandidaten, vorgabe_fuer(uid, stueck_id, mappe_id)) or kandidaten[0]


def vorgabe_optionen(tags, mappe_id):
    """Mögliche Zuweisungen für einen Musikanten: Instrument + Nummer, z.B. "1. Posaune", "2. Tenorhorn"."""
    vorhanden = {(familie(r["stimme"]), _nummer(r["stimme"])) for r in alle(
        """SELECT s.stimme FROM stimmen s JOIN mappe_stuecke ms ON ms.stueck_id=s.stueck_id
           WHERE ms.mappe_id=? AND s.stimme<>''""", mappe_id)}
    optionen = []
    for t in tags:
        nummern = {n for f, n in vorhanden if f == t} | {1, 2, 3}
        optionen += [f"{n}. {t}" if n else t for n in sorted(nummern)]
    return optionen


def musikant_auswahl(uid, stueck_id, instrumente=None, mappe_id=None):
    """(kandidaten, gewaehlt): alle Stimmen des Stücks zu den Instrumenten des Musikanten und die
    Stimme, die ihm angezeigt wird: seine eigene Wahl für dieses Stück, sonst die vom Archivar
    festgelegte (Stück > Mappe), sonst dieselbe Stimme wie bei seiner letzten Wahl."""
    kandidaten = kandidaten_fuer(uid, stueck_id, instrumente)
    if not kandidaten:
        return [], None
    wahl = eins("SELECT * FROM stimmen_wahl WHERE benutzer_id=? AND stueck_id=?", uid, stueck_id)
    if wahl:
        for k in kandidaten:
            if k["id"] == wahl["stimme_id"]:
                return kandidaten, k
        for k in kandidaten:
            if stimme_schluessel(k["stimme"]) == stimme_schluessel(wahl["stimme_name"]):
                return kandidaten, k
    treffer = _treffer(kandidaten, vorgabe_fuer(uid, stueck_id, mappe_id))
    if treffer:
        return kandidaten, treffer
    letzte = eins("SELECT stimme_name FROM stimmen_wahl WHERE benutzer_id=? ORDER BY gewaehlt DESC, rowid DESC LIMIT 1", uid)
    if letzte and letzte["stimme_name"]:
        treffer = _treffer([k for k in kandidaten if familie(k["stimme"]) == familie(letzte["stimme_name"])],
                           letzte["stimme_name"])
        if treffer and passt_zu(treffer["stimme"], letzte["stimme_name"]):
            return kandidaten, treffer
    return kandidaten, kandidaten[0]


def alphabetisch(text):
    """Sortierschlüssel nach deutschem Alphabet (Ä wie A, ß wie ss, Groß/klein egal)."""
    t = unicodedata.normalize("NFKD", text or "").casefold().replace("ß", "ss")
    return "".join(ch for ch in t if not unicodedata.combining(ch))


def mappe_stuecke(mappe_id):
    """Stücke einer Mappe – standardmäßig alphabetisch, sonst in der eigenen Reihenfolge."""
    stuecke = alle("""SELECT st.*, ms.position FROM mappe_stuecke ms JOIN stuecke st ON st.id=ms.stueck_id
                      WHERE ms.mappe_id=? ORDER BY ms.position""", mappe_id)
    m = eins("SELECT sortierung FROM mappen WHERE id=?", mappe_id)
    if not m or m["sortierung"] != "eigene":
        stuecke = sorted(stuecke, key=lambda st: alphabetisch(st["titel"]))
    return stuecke


def musikant_stimmen_in_mappe(benutzer, mappe_id):
    """[(stueck, kandidaten, gewaehlt)] in der Reihenfolge der Mappe."""
    tags = benutzer.instrumente()
    return [(st, *musikant_auswahl(benutzer.id, st["id"], tags, mappe_id)) for st in mappe_stuecke(mappe_id)]


def musikant_darf(stimme_row):
    if familie(stimme_row["stimme"]) not in set(current_user.instrumente()):
        return False
    a = auftritt_stand()
    if a and a["stueck_id"] == stimme_row["stueck_id"]:
        return True
    return eins("""SELECT 1 FROM mappe_freigaben f JOIN mappe_stuecke ms ON ms.mappe_id=f.mappe_id
                   WHERE f.benutzer_id=? AND ms.stueck_id=?""", current_user.id, stimme_row["stueck_id"]) is not None


def dateiname_sicher(text):
    text = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", text or "").strip()
    return re.sub(r"\s+", " ", text)[:120] or "Noten"


# --------------------------------------------------------------------------- Archiv (Archivar)

@app.route("/archiv")
@archivar_noetig
def archiv():
    q = request.args.get("q", "").strip()
    sql = """SELECT st.*, (SELECT COUNT(*) FROM stimmen s WHERE s.stueck_id=st.id) anzahl FROM stuecke st
             WHERE st.geloescht IS NULL"""
    args = []
    if q:
        like = f"%{q}%"
        sql += """ AND (st.titel LIKE ? OR st.komponist LIKE ? OR st.arrangeur LIKE ?
                   OR st.id IN (SELECT stueck_id FROM stimmen WHERE stimme LIKE ?))"""
        args = [like] * 4
    stuecke = alle(sql + " ORDER BY st.titel COLLATE NOCASE", *args)
    stimmen = stimmen_je_stueck("SELECT * FROM stimmen")
    return render_template("archiv.html", auftrennen=AUFTRENNEN, stuecke=stuecke, stimmen=stimmen, q=q,
                           gesamt=eins("""SELECT COUNT(*) n FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                                          WHERE st.geloescht IS NULL""")["n"],
                           papierkorb=eins("SELECT COUNT(*) n FROM stuecke WHERE geloescht IS NOT NULL")["n"])


def pdf_hat_text(pfad):
    """True, wenn die PDF eine Textebene hat (am Computer gesetzt oder vom Scanner per Texterkennung)."""
    try:
        for seite in PdfReader(pfad).pages[:3]:
            if len((seite.extract_text() or "").strip()) > 20:
                return True
    except Exception:
        pass
    return False


def seitenbereiche_umrechnen(teile, aenderungen, seiten_vorher):
    """Seitenbereiche des Originals auf die ausgerichtete PDF umrechnen (geteilte Doppelseiten = 2 Seiten)."""
    geteilt = {a["seite"]: a["neu"] for a in aenderungen if a.get("geteilt") and a.get("neu")}
    if not geteilt:
        return teile
    plan, neu = {}, 1
    for alt in range(1, max(seiten_vorher, max(t["bis"] for t in teile)) + 1):
        plan[alt] = geteilt.get(alt, [neu])
        neu = plan[alt][-1] + 1
    return [dict(t, von=plan[t["von"]][0], bis=plan[t["bis"]][-1]) for t in teile]


def pdf_aufnehmen(inhalt, dateiname, herkunft=""):
    """Eine PDF ins Archiv aufnehmen (aus dem Browser oder aus einer E-Mail): Kopf lesen,
    Stimmensätze auftrennen, Stimmen zum Prüfen anlegen. Gibt ein Ergebnis-dict zurück."""
    dateiname = os.path.basename(dateiname or "Scan.pdf")
    if not dateiname.lower().endswith(".pdf"):
        return {"fehler": f"{dateiname}: keine PDF-Datei"}
    if not inhalt.startswith(b"%PDF-"):
        return {"fehler": f"{dateiname}: Datei ist keine gültige PDF"}
    name = uuid.uuid4().hex + ".pdf"
    pfad = os.path.join(PDF_ORDNER, name)
    with open(pfad, "wb") as fh:
        fh.write(inhalt)
    # Eingescannte Seiten richtig drehen und gerade rücken (vor dem Lesen des Notenkopfs: OCR braucht gerade Seiten)
    analyse_pfad, lage, aenderungen = pfad, "", []
    try:
        neu_name = uuid.uuid4().hex + ".pdf"
        aenderungen = ausrichten.pdf_ausrichten(pfad, os.path.join(PDF_ORDNER, neu_name))
        if aenderungen:
            lage = ausrichten.beschreibung(aenderungen)
            if not pdf_hat_text(pfad):           # Textebene des Scanners geht beim Neuschreiben verloren
                os.remove(pfad)
                name, pfad = neu_name, os.path.join(PDF_ORDNER, neu_name)
                analyse_pfad = pfad
            else:                                 # Kopf aus der Textebene des Originals lesen
                analyse_pfad = pfad
                name, pfad = neu_name, os.path.join(PDF_ORDNER, neu_name)
    except Exception:
        lage = ""
    try:
        info, teile = analysiere_sammel_pdf(analyse_pfad, dateiname)
    except Exception:
        for x in {pfad, analyse_pfad}:
            if os.path.exists(x):
                os.remove(x)
        return {"fehler": f"{dateiname}: PDF konnte nicht gelesen werden"}
    if analyse_pfad != pfad:
        # Kopf wurde im Original gelesen, geschnitten wird die ausgerichtete Fassung: geteilte Doppelseiten
        # verschieben dort alle folgenden Seiten – Seitenbereiche umrechnen, sonst landen fremde Seiten in einer Stimme.
        teile = seitenbereiche_umrechnen(teile, aenderungen, seitenzahl(os.path.basename(analyse_pfad)))
        if os.path.exists(analyse_pfad):
            os.remove(analyse_pfad)
    if not info["stimme"] and len(teile) <= 1:
        info["stimme"] = eigene_stimme(info["rohtext"], os.path.splitext(dateiname)[0])
    titel = info["titel"] or os.path.splitext(dateiname)[0]
    sid = stueck_finden_oder_anlegen(titel, info["komponist"], info["arrangeur"])
    originalname = f"{dateiname} ({herkunft})" if herkunft else dateiname
    if len(teile) > 1:
        # Sammel-PDF (ganzer Stimmensatz): in einzelne Stimmen auftrennen,
        # alle Stimmen bekommen Titel, Komponist und Arrangeur des Stücks.
        for t in teile:
            db().execute("""INSERT INTO stimmen(stueck_id, stimme, datei, originalname, rohtext, quelle,
                            geprueft, quelldatei, seiten) VALUES(?,?,?,?,?,?,0,?,?)""",
                         (sid, t["stimme"], pdf_teil_speichern(name, t["von"], t["bis"]),
                          f"{originalname} (S. {t['von']}–{t['bis']})", info["rohtext"], info["quelle"],
                          name, f"{t['von']}-{t['bis']}"))
        return {"fehler": "", "anzahl": len(teile), "stueck_id": sid, "titel": titel,
                "aufgeteilt": f"{dateiname}: {len(teile)} Stimmen erkannt", "lage": lage and f"{dateiname}: {lage}"}
    db().execute("""INSERT INTO stimmen(stueck_id, stimme, datei, originalname, rohtext, quelle, geprueft)
                    VALUES(?,?,?,?,?,?,0)""",
                 (sid, info["stimme"], name, originalname, info["rohtext"], info["quelle"]))
    return {"fehler": "", "anzahl": 1, "stueck_id": sid, "titel": titel, "aufgeteilt": "",
            "lage": lage and f"{dateiname}: {lage}"}


# --------------------------------------------------------------------------- E-Mail-Import

MAIL_FELDER = ("mail_host", "mail_port", "mail_benutzer", "mail_passwort", "mail_ordner", "mail_absender",
               "mail_uid", "mail_uidvalidity", "mail_zuletzt", "mail_intervall")
MAIL_SPERRE = threading.Lock()      # nie zwei Abrufe gleichzeitig (Knopf + Hintergrund)


def mail_intervall(e=None):
    """Minuten zwischen automatischen Abrufen (nur mit server.py); 0 = aus."""
    wert = (e or einstellungen())["mail_intervall"]
    try:
        return max(0, int(wert)) if wert != "" else 10
    except ValueError:
        return 10


def einstellungen():
    werte = {r["schluessel"]: r["wert"] for r in alle("SELECT * FROM einstellungen")}
    return {k: werte.get(k) or "" for k in MAIL_FELDER}


def einstellung_setzen(**werte):
    for k, v in werte.items():
        db().execute("INSERT OR REPLACE INTO einstellungen(schluessel, wert) VALUES(?,?)", (k, str(v)))
    g.pop("funktionen", None)


# Funktionen, die der Admin für die ganze Kapelle ein- oder ausschalten kann (Standard: alle an)
FUNKTIONEN = {
    "termine": ("Termine", "Proben und Auftritte ansetzen; Musikanten melden sich an oder ab, die Anwesenheit "
                "erscheint nach Registern geordnet."),
    "live": ("Live (Probe & Auftritt)", "Der Kapellmeister schaltet ein Stück – bei allen öffnet sich sofort die "
             "eigene Stimme. Zeigt auch, wer da ist und welche Stimme fehlt."),
    "notizen": ("Handschriftliche Notizen", "Musikanten können mit Finger oder Stift auf ihre Noten schreiben."),
    "omr": ("Notenerkennung (MusicXML)", "Erstellt aus jeder eingelesenen Stimme im Hintergrund eine MusicXML-Datei "
            "für MuseScore & Co. Braucht viel Rechenleistung."),
}


def funktion(name):
    """Ist die Funktion eingeschaltet? (je Anfrage einmal aus der Datenbank gelesen)"""
    if "funktionen" not in g:
        werte = {r["schluessel"][9:]: r["wert"] for r in alle("SELECT * FROM einstellungen WHERE schluessel LIKE 'funktion_%'")}
        g.funktionen = {k: werte.get(k, "1") != "0" for k in FUNKTIONEN}
    return g.funktionen.get(name, True)


def _funktionen_fuer_vorlagen():
    return {"funktion": funktion, "FUNKTIONEN": FUNKTIONEN}


def funktion_noetig(name):
    """Ausgeschaltete Funktionen gibt es nicht – auch nicht über die direkte Adresse."""
    def deko(f):
        @wraps(f)
        def inner(*a, **kw):
            if not funktion(name):
                abort(404)
            return f(*a, **kw)
        return inner
    return deko


def mail_eingerichtet(e=None):
    e = e or einstellungen()
    return bool(e["mail_host"] and e["mail_benutzer"] and e["mail_passwort"] and e["mail_absender"])


def mail_abrufen(imap_klasse=None):
    """Neue Scans aus dem Postfach holen. Gibt [(ok, text)] zurück und protokolliert alles."""
    if not MAIL_SPERRE.acquire(blocking=False):
        return [(False, "Das Postfach wird gerade schon abgerufen – bitte kurz warten.")]
    try:
        return _mail_abrufen(imap_klasse)
    finally:
        MAIL_SPERRE.release()


def _mail_abrufen(imap_klasse):
    e = einstellungen()
    if not mail_eingerichtet(e):
        return [(False, "E-Mail-Import ist noch nicht eingerichtet.")]
    konfig = {"host": e["mail_host"], "port": e["mail_port"] or 993, "benutzer": e["mail_benutzer"],
              "passwort": e["mail_passwort"], "ordner": e["mail_ordner"] or "INBOX",
              "absender": [a for a in re.split(r"[,;\s]+", e["mail_absender"]) if a],
              "uid": e["mail_uid"], "uidvalidity": e["mail_uidvalidity"]}
    betroffen = set()

    def aufnehmen(name, inhalt, herkunft):
        ergebnis = pdf_aufnehmen(inhalt, name, herkunft)
        if not ergebnis["fehler"]:
            betroffen.add(ergebnis["stueck_id"])
            db().commit()          # jede Datei sofort sichern
        return ergebnis

    try:
        meldungen, uid, uidvalidity = mail_import.abrufen(konfig, aufnehmen, imap_klasse)
        einstellung_setzen(mail_uid=uid, mail_uidvalidity=uidvalidity)
    except Exception as fehler:            # Verbindung, Anmeldung, Ordner …
        text = str(fehler) or fehler.__class__.__name__
        if isinstance(fehler, bytes):
            text = fehler.decode(errors="replace")
        meldungen = [(False, f"Abruf fehlgeschlagen: {text}")]
    for sid in betroffen:
        doppelt = doppelte_stimmen(sid)
        if doppelt:
            meldungen.append((False, f"In „{eins('SELECT titel FROM stuecke WHERE id=?', sid)['titel']}“ gibt es "
                                     f"Stimmen doppelt ({', '.join(doppelt)}) – beim Prüfen auswählen."))
    einstellung_setzen(mail_zuletzt=datetime.now().strftime("%d.%m.%Y %H:%M"))
    for ok, text in meldungen:
        db().execute("INSERT INTO mail_protokoll(ok, text) VALUES(?,?)", (1 if ok else 0, text))
    db().execute("DELETE FROM mail_protokoll WHERE id NOT IN (SELECT id FROM mail_protokoll ORDER BY id DESC LIMIT 200)")
    db().commit()
    return meldungen


@app.route("/mail-import", methods=["GET", "POST"])
@admin_noetig
def mail_einstellungen():
    if request.method == "POST":
        if request.form.get("aktion") == "speichern":
            werte = {k: request.form.get(k, "").strip() for k in
                     ("mail_host", "mail_port", "mail_benutzer", "mail_ordner", "mail_absender", "mail_intervall")}
            if request.form.get("mail_passwort"):
                werte["mail_passwort"] = request.form["mail_passwort"]
            alt = einstellungen()
            if (werte["mail_host"], werte["mail_benutzer"], werte["mail_ordner"]) != \
                    (alt["mail_host"], alt["mail_benutzer"], alt["mail_ordner"]):
                werte.update(mail_uid="", mail_uidvalidity="")      # anderes Postfach: neu beginnen
            einstellung_setzen(**werte)
            db().commit()
            flash("E-Mail-Import gespeichert.", "ok")
        elif request.form.get("aktion") == "passwort_loeschen":
            einstellung_setzen(mail_passwort="")
            db().commit()
            flash("Passwort gelöscht – der Import ist damit ausgeschaltet.", "ok")
        return redirect(url_for("mail_einstellungen"))
    e = einstellungen()
    return render_template("mail_import.html", e=e, eingerichtet=mail_eingerichtet(e), basis=BASIS.replace("\\", "/"), intervall=mail_intervall(e),
                           protokoll=alle("SELECT * FROM mail_protokoll ORDER BY id DESC LIMIT 30"))


@app.route("/mail-import/abrufen", methods=["POST"])
@archivar_noetig
def mail_jetzt_abrufen():
    meldungen = mail_abrufen()
    neu = [t for ok, t in meldungen if ok]
    if neu:
        flash(f"{len(neu)} PDF(s) aus E-Mails eingelesen. Bitte prüfen.", "ok")
    for ok, text in meldungen:
        if not ok:
            flash(text, "fehler")
    if not meldungen:
        flash("Keine neuen Scans im Postfach.", "ok")
    return redirect(url_for("pruefen") if neu else (request.form.get("zurueck") or url_for("einlesen")))


@app.route("/einlesen", methods=["GET", "POST"])
@archivar_noetig
def einlesen():
    if request.method == "POST":
        anzahl, fehler, aufgeteilt, betroffen = 0, [], [], set()
        for f in request.files.getlist("pdfs"):
            if not f or not f.filename:
                continue
            ergebnis = pdf_aufnehmen(f.read(), f.filename)
            if ergebnis["fehler"]:
                fehler.append(ergebnis["fehler"])
                continue
            anzahl += ergebnis["anzahl"]
            betroffen.add(ergebnis["stueck_id"])
            if ergebnis["aufgeteilt"]:
                aufgeteilt.append(ergebnis["aufgeteilt"])
            if ergebnis.get("lage"):
                aufgeteilt.append(ergebnis["lage"])
        db().commit()
        if anzahl:
            flash(f"{anzahl} Stimme(n) eingelesen. Bitte die erkannten Daten prüfen.", "ok")
        for a in aufgeteilt:
            flash(a if "ausgerichtet" in a else f"Aufgetrennt – {a}.", "ok")
        for sid in betroffen:
            doppelt = doppelte_stimmen(sid)
            if doppelt:
                flash(f"Achtung: In „{eins('SELECT titel FROM stuecke WHERE id=?', sid)['titel']}“ gibt es Stimmen doppelt "
                      f"({', '.join(doppelt)}) – beim Prüfen wählst du, welche Fassung bleibt.", "fehler")
        for fe in fehler:
            flash(fe, "fehler")
        return redirect(url_for("pruefen") if anzahl else url_for("einlesen"))
    e = einstellungen()
    return render_template("einlesen.html", mail=e, mail_an=mail_eingerichtet(e), omr=omr_stand())


@app.route("/pruefen", methods=["GET", "POST"])
@archivar_noetig
def pruefen():
    if request.method == "POST":
        if request.form.get("loeschen"):
            return stimme_loeschen_intern(int(request.form["loeschen"]), url_for("pruefen"))
        if request.form.get("aktion") == "markierte_loeschen":
            n = 0
            for sid in request.form.getlist("ids", type=int):
                # nur noch ungeprüfte Stimmen aus dieser Liste
                if request.form.get(f"ok_{sid}") and eins("SELECT 1 FROM stimmen WHERE id=? AND geprueft=0", sid):
                    stimme_in_papierkorb(sid)
                    n += 1
            db().commit()
            flash(f"{n} Stimme(n) in den Papierkorb gelegt." if n else "Keine Stimme markiert.", "ok")
            return redirect(url_for("pruefen"))
        n, weg = 0, []
        ids_ok = [sid for sid in request.form.getlist("ids", type=int) if request.form.get(f"ok_{sid}")]
        betroffen = [r["stueck_id"] for r in alle(
            f"SELECT stueck_id FROM stimmen WHERE id IN ({','.join('?' * len(ids_ok))})", *ids_ok)] if ids_ok else []
        for sid in request.form.getlist("ids", type=int):
            if not request.form.get(f"ok_{sid}"):
                continue
            wahl = request.form.get(f"doppelt_{sid}", "alt")
            alte = [int(x) for x in request.form.get(f"doppelt_ids_{sid}", "").split(",") if x.isdigit()]
            if alte and wahl == "alt":                      # neue Fassung verwerfen
                weg.append(sid)
                continue
            stimme_speichern(sid, request.form.get(f"titel_{sid}", ""),
                             request.form.get(f"komponist_{sid}", "").strip(),
                             request.form.get(f"arrangeur_{sid}", "").strip(),
                             request.form.get(f"stimme_{sid}", ""))
            n += 1
            if alte and wahl == "neu":                      # alte Fassung(en) ersetzen
                weg += [a for a in alte if a != sid]
        for sid in set(weg):                                # doppelte Fassungen: in den Papierkorb
            if eins("SELECT 1 FROM stimmen WHERE id=?", sid):
                stimme_in_papierkorb(sid)
        db().commit()
        # eine sortierte PDF je Stück, auf die alle Stimmen verweisen (auch Stücke, aus denen etwas wegging)
        gesamt_pdfs_speichern(betroffen + [r["stueck_id"] for r in alle(
            f"SELECT stueck_id FROM stimmen WHERE id IN ({','.join('?' * len(ids_ok))})", *ids_ok)] if ids_ok else [])
        flash(f"{n} Stimme(n) übernommen." + (f" {len(set(weg))} doppelte Fassung(en) in den Papierkorb gelegt."
                                              if weg else ""), "ok")
        return redirect(url_for("pruefen"))
    eintraege = alle("""SELECT s.*, st.titel, st.komponist, st.arrangeur FROM stimmen s
                        JOIN stuecke st ON st.id=s.stueck_id WHERE s.geprueft=0 AND st.geloescht IS NULL
                        ORDER BY s.id""")
    # Gibt es diese Stimme im Stück schon (früher eingelesen)?
    doppelt = {}
    for e in eintraege:
        if e["stimme"]:
            vorhanden = [r for r in alle("SELECT * FROM stimmen WHERE stueck_id=? AND id<?", e["stueck_id"], e["id"])
                         if stimme_schluessel(r["stimme"]) == stimme_schluessel(e["stimme"])]
            if vorhanden:
                doppelt[e["id"]] = vorhanden
    return render_template("pruefen.html", eintraege=eintraege, bekannte=bekannte_stimmen(), doppelt=doppelt,
                           mxl_offen=musicxml_liste("") if funktion("omr") else [],
                           mxl_abweichend=musicxml_liste("abweichend") if funktion("omr") else [])


MXL_PRUEF_SQL = """FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                   WHERE s.musicxml IS NOT NULL AND s.omr_status IN ('fertig','manuell')
                     AND st.geloescht IS NULL AND s.musicxml_pruefung=?"""


def musicxml_offen_anzahl():
    return eins("SELECT COUNT(*) n " + MXL_PRUEF_SQL, "")["n"]


@app.template_filter("zeilen_abweichend")
def zeilen_abweichend(row):
    """Anzahl der Zeilen, die laut gespeichertem Zeilenabgleich vom Scan abweichen (None = noch nicht geprüft)."""
    try:
        bericht = json.loads(row["musicxml_zeilen"] or "null")
    except (ValueError, KeyError, IndexError):
        return None
    if not bericht or bericht.get("datei") != row["musicxml"] or not bericht.get("zeilen"):
        return None
    return bericht.get("abweichend", 0)


def musicxml_liste(pruefung):
    return alle("SELECT s.*, st.titel " + MXL_PRUEF_SQL + " ORDER BY st.titel COLLATE NOCASE, s.id", pruefung)


@app.route("/stimme/<int:sid>/musicxml.xml")
@login_required
def stimme_musicxml_text(sid):
    """MusicXML unkomprimiert für die Anzeige im Browser (OpenSheetMusicDisplay)."""
    row = stimme_mit_zugriff(sid)
    pfad = os.path.join(MXL_ORDNER, row["musicxml"] or "")
    if not row["musicxml"] or not os.path.exists(pfad):
        abort(404)
    with open(pfad, "rb") as f:
        inhalt = f.read()
    try:
        xml = omr_noten._partitur_xml(inhalt) if inhalt[:2] == b"PK" else inhalt
    except Exception:
        abort(404)
    antwort = Response(xml, mimetype="application/xml")
    antwort.headers["Cache-Control"] = "private, no-cache"
    return antwort


@app.route("/stimme/<int:sid>/vergleich", methods=["GET", "POST"])
@login_required
@funktion_noetig("omr")
def musicxml_vergleich(sid):
    """PDF und erkannte Noten nebeneinander: Archivar bestätigt, dass die MusicXML stimmt (oder nicht)."""
    row = stimme_mit_zugriff(sid)
    if request.method == "POST":
        if not current_user.ist_archivar:
            abort(403)
        aktion = request.form.get("aktion")
        if aktion == "zeilen":
            if not funktion("omr") or not omr_noten.audiveris_finden():
                flash("Die Notenerkennung ist nicht verfügbar.", "fehler")
            elif row["omr_status"] in ("wartet", "laeuft", "zeilen"):
                flash("Diese Stimme wird gerade schon erkannt.", "ok")
            else:
                db().execute("UPDATE stimmen SET omr_status='zeilen' WHERE id=?", (sid,))
                db().commit()
                omr_im_hintergrund()
                flash("Die auffälligen Zeilen werden im Hintergrund neu erkannt (dauert etwa eine Minute). "
                      "Lade die Seite danach neu.", "ok")
            return redirect(url_for("musicxml_vergleich", sid=sid))
        if aktion in ("ok", "abweichend", "offen"):
            db().execute("UPDATE stimmen SET musicxml_pruefung=?, musicxml_notiz=? WHERE id=?",
                         ("" if aktion == "offen" else aktion, request.form.get("notiz", "").strip()[:500], sid))
            db().commit()
            flash({"ok": "Als übereinstimmend markiert.", "abweichend": "Als abweichend markiert – bitte in MuseScore "
                   "korrigieren und die korrigierte Fassung hochladen.", "offen": "Prüfung zurückgesetzt."}[aktion], "ok")
        if request.form.get("weiter"):
            naechste = eins("SELECT s.id " + MXL_PRUEF_SQL + " AND s.id<>? ORDER BY st.titel COLLATE NOCASE, s.id", "", sid)
            if naechste:
                return redirect(url_for("musicxml_vergleich", sid=naechste["id"]))
            return redirect(url_for("pruefen") + "#musicxml")
        return redirect(url_for("musicxml_vergleich", sid=sid))
    if not row["musicxml"]:
        abort(404)
    auffaellig = []
    try:
        with open(os.path.join(MXL_ORDNER, row["musicxml"]), "rb") as f:
            auffaellig = omr_noten.takte_pruefen(f.read())[1]
    except Exception:
        pass
    weitere = musicxml_offen_anzahl() - (1 if row["musicxml_pruefung"] == "" else 0)
    zeilen = zeilen_bericht(row) if row["omr_status"] not in ("laeuft", "zeilen") else None
    return render_template("vergleich.html", s=row, auffaellig=auffaellig, weitere=weitere, zeilen=zeilen,
                           omr_programm=bool(omr_noten.audiveris_finden()))


@app.route("/stimme/<int:sid>", methods=["GET", "POST"])
@archivar_noetig
def stimme_bearbeiten(sid):
    row = eins("""SELECT s.*, st.titel, st.komponist, st.arrangeur FROM stimmen s
                  JOIN stuecke st ON st.id=s.stueck_id WHERE s.id=?""", sid)
    if not row:
        abort(404)
    if request.method == "POST":
        stimme_speichern(sid, request.form.get("titel", ""), request.form.get("komponist", "").strip(),
                         request.form.get("arrangeur", "").strip(), request.form.get("stimme", ""))
        db().commit()
        flash("Gespeichert.", "ok")
        naechste = eins("""SELECT s.id FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                           WHERE s.geprueft=0 AND st.geloescht IS NULL ORDER BY s.id""")
        if request.form.get("weiter") and naechste:
            return redirect(url_for("stimme_bearbeiten", sid=naechste["id"]))
        neu = eins("SELECT stueck_id FROM stimmen WHERE id=?", sid)
        return redirect(url_for("stueck", stid=neu["stueck_id"]))
    titel = [r["titel"] for r in alle("SELECT titel FROM stuecke WHERE geloescht IS NULL ORDER BY titel COLLATE NOCASE")]
    return render_template("stimme.html", s=row, omr_text=OMR_STATUS, omr_programm=bool(omr_noten.audiveris_finden()), bekannte=bekannte_stimmen(), titel_liste=titel)


def notizen_drehen(sid, drehung, alt_format):
    """Handschriftliche Notizen (Koordinaten 0…10000) mit der Seite drehen (drehung: gegen den Uhrzeigersinn)."""
    if not drehung:
        return
    for n in alle("SELECT * FROM notizen WHERE stimme_id=?", sid):
        try:
            striche = json.loads(n["striche"])
        except ValueError:
            continue
        for st in striche:
            p = st.get("p") or []
            neu = []
            for i in range(0, len(p) - 1, 2):
                x, y = p[i], p[i + 1]
                if drehung == 90:
                    x, y = y, 10000 - x
                elif drehung == 270:
                    x, y = 10000 - y, x
                else:
                    x, y = 10000 - x, 10000 - y
                neu += [round(x), round(y)]
            st["p"] = neu
            if drehung in (90, 270) and isinstance(st.get("b"), (int, float)):
                st["b"] = st["b"] * alt_format                # Strichstärke ist relativ zur Seitenbreite
        db().execute("UPDATE notizen SET striche=? WHERE benutzer_id=? AND stimme_id=? AND seite=?",
                     (json.dumps(striche, separators=(",", ":")), n["benutzer_id"], sid, n["seite"]))


def notizen_umnummerieren(sid, aenderungen, seiten_vorher):
    """Nach dem Teilen von Doppelseiten: Notizen auf die neuen Seitennummern legen. Striche auf einer geteilten
    Seite kommen auf die linke oder rechte neue Seite (nach ihrem ersten Punkt) und werden gestreckt."""
    geteilt = {a["seite"]: a["neu"] for a in aenderungen if a.get("geteilt") and a.get("neu")}
    if not geteilt:
        return
    plan, neu = {}, 1
    for alt in range(1, seiten_vorher + 1):
        plan[alt] = geteilt.get(alt, [neu])
        neu = plan[alt][-1] + 1
    zeilen = alle("SELECT * FROM notizen WHERE stimme_id=?", sid)
    db().execute("DELETE FROM notizen WHERE stimme_id=?", (sid,))
    neue = {}
    for n in zeilen:
        try:
            striche = json.loads(n["striche"])
        except ValueError:
            continue
        ziel = plan.get(n["seite"], [n["seite"]])
        for st in striche:
            p = st.get("p") or []
            if len(ziel) == 2 and len(p) >= 2:
                rechts = p[0] >= 5000
                st["p"] = [round(min(10000, max(0, (v - (5000 if rechts else 0)) * 2))) if i % 2 == 0 else v
                           for i, v in enumerate(p)]
                if isinstance(st.get("b"), (int, float)):
                    st["b"] = st["b"] * 2                    # relativ zur (jetzt halb so breiten) Seite
                seite = ziel[1 if rechts else 0]
            else:
                seite = ziel[0]
            neue.setdefault((n["benutzer_id"], seite), {"striche": [], "zeit": n["zeit"]})["striche"].append(st)
    for (bid, seite), w in neue.items():
        db().execute("INSERT OR REPLACE INTO notizen(benutzer_id, stimme_id, seite, striche, zeit) VALUES(?,?,?,?,?)",
                     (bid, sid, seite, json.dumps(w["striche"], separators=(",", ":")), w["zeit"]))


@app.route("/stimme/<int:sid>/ausrichten", methods=["POST"])
@archivar_noetig
def stimme_ausrichten(sid):
    """PDF einer Stimme automatisch ausrichten oder von Hand um 90°/180° drehen."""
    row = eins("SELECT * FROM stimmen WHERE id=?", sid)
    if not row:
        abort(404)
    aktion = request.form.get("aktion", "auto")
    alt_pfad = os.path.join(PDF_ORDNER, row["datei"])
    neu_name = uuid.uuid4().hex + ".pdf"
    neu_pfad = os.path.join(PDF_ORDNER, neu_name)
    try:
        leser = PdfReader(alt_pfad)
        erste = leser.pages[0]
        breite, hoehe = float(erste.mediabox.width), float(erste.mediabox.height)
        if int(erste.get("/Rotate", 0) or 0) % 180:
            breite, hoehe = hoehe, breite
        if aktion == "auto":
            aenderungen = ausrichten.pdf_ausrichten(alt_pfad, neu_pfad)
        elif aktion in ("rechts", "links", "kopf"):
            drehung = {"rechts": 270, "links": 90, "kopf": 180}[aktion]
            aenderungen = ausrichten.pdf_ausrichten(alt_pfad, neu_pfad, seiten_drehung={
                i: (drehung, 0.0) for i in range(len(leser.pages))})
        else:
            abort(400)
    except Exception as e:
        if os.path.exists(neu_pfad):
            os.remove(neu_pfad)
        flash(f"Die PDF konnte nicht ausgerichtet werden: {e}", "fehler")
        return redirect(url_for("stimme_bearbeiten", sid=sid))
    if not aenderungen:
        flash("Alle Seiten stehen schon richtig und gerade – nichts geändert.", "ok")
        return redirect(url_for("stimme_bearbeiten", sid=sid))
    gedreht = {a["drehung"] for a in aenderungen if a["drehung"]}
    db().execute("UPDATE stimmen SET datei=?, musicxml_zeilen=NULL WHERE id=?", (neu_name, sid))
    if len(gedreht) == 1:
        notizen_drehen(sid, gedreht.pop(), breite / hoehe if hoehe else 1)
    notizen_umnummerieren(sid, aenderungen, len(leser.pages))
    meldung = ausrichten.beschreibung(aenderungen)
    # Noten aus einem verdrehten Scan sind wertlos: neu erkennen (von Hand hochgeladene bleiben)
    if any(a["drehung"] or a.get("geteilt") for a in aenderungen) and funktion("omr") \
            and row["omr_status"] in ("fertig", "fehler"):
        db().execute("UPDATE stimmen SET omr_status='wartet', omr_meldung='' WHERE id=?", (sid,))
        meldung += " Die Noten werden neu erkannt."
    db().commit()
    dateien_loeschen_falls_unbenutzt([row["datei"]])
    if any(a["drehung"] or a.get("geteilt") for a in aenderungen) and funktion("omr"):
        omr_im_hintergrund()
    flash(meldung, "ok")
    return redirect(url_for("stimme_bearbeiten", sid=sid))


def stimme_loeschen_intern(sid, ziel):
    row = eins("SELECT * FROM stimmen WHERE id=?", sid)
    if row:
        stimme_in_papierkorb(sid)
        db().commit()
        flash(f"Stimme „{row['stimme'] or row['originalname']}“ in den Papierkorb gelegt.", "ok")
    return redirect(ziel)


@app.route("/stimme/<int:sid>/loeschen", methods=["POST"])
@archivar_noetig
def stimme_loeschen(sid):
    row = eins("SELECT stueck_id FROM stimmen WHERE id=?", sid)
    ziel = url_for("archiv")
    if row and eins("SELECT COUNT(*) n FROM stimmen WHERE stueck_id=?", row["stueck_id"])["n"] > 1:
        ziel = url_for("stueck", stid=row["stueck_id"])
    return stimme_loeschen_intern(sid, ziel)


def stimme_mit_zugriff(sid):
    """Stimme laden und prüfen, ob der angemeldete Benutzer sie sehen darf (sonst 403/404)."""
    row = eins("SELECT s.*, st.titel FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id WHERE s.id=?", sid)
    if not row:
        abort(404)
    if current_user.ist_kapellmeister:
        if not eins("SELECT 1 FROM mappe_stuecke WHERE stueck_id=?", row["stueck_id"]):
            abort(403)          # Kapellmeister: alle Stimmen der Stücke in Mappen
    elif not current_user.ist_archivar and not musikant_darf(row):
        abort(403)
    return row


@app.route("/stimme/<int:sid>/pdf")
@login_required
def stimme_pdf(sid):
    row = stimme_mit_zugriff(sid)
    name = dateiname_sicher(f"{row['titel']} - {row['stimme'] or 'Stimme'}") + ".pdf"
    return send_file(os.path.join(PDF_ORDNER, row["datei"]), mimetype="application/pdf",
                     as_attachment=bool(request.args.get("download")), download_name=name)


# --------------------------------------------------------------------------- Notenerkennung (MusicXML)

OMR_SPERRE = threading.Lock()       # immer nur eine Erkennung gleichzeitig (braucht viel Speicher)
OMR_STATUS = {"wartet": "wartet auf Erkennung", "laeuft": "wird gerade erkannt", "fertig": "erkannt",
              "fehler": "Erkennung fehlgeschlagen", "manuell": "von Hand hochgeladen",
              "zeilen": "auffällige Zeilen werden neu erkannt"}


def omr_stand():
    z = {r["omr_status"]: r["n"] for r in alle("SELECT omr_status, COUNT(*) n FROM stimmen GROUP BY omr_status")}
    return {"programm": bool(omr_noten.audiveris_finden()), "aktiv": OMR_SPERRE.locked(),
            "wartet": z.get("wartet", 0) + z.get("laeuft", 0) + z.get("zeilen", 0), "fertig": z.get("fertig", 0) + z.get("manuell", 0),
            "fehler": z.get("fehler", 0)}


def omr_verarbeiten(ausgabe=None, stopp=None, max_anzahl=None):
    """Wartende Stimmen nacheinander erkennen. Gibt die Anzahl verarbeiteter Stimmen zurück."""
    if not funktion("omr"):                # vom Admin ausgeschaltet: Stimmen warten einfach
        return 0
    if not OMR_SPERRE.acquire(blocking=False):
        return 0
    try:
        programm = omr_noten.audiveris_finden()
        if not programm:
            return 0
        db().execute("UPDATE stimmen SET omr_status='wartet' WHERE omr_status='laeuft'")   # z.B. nach Neustart
        db().commit()
        n = 0
        while not (stopp and stopp.is_set()) and (max_anzahl is None or n < max_anzahl):
            z = eins("""SELECT s.* FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                        WHERE s.omr_status='zeilen' AND st.geloescht IS NULL ORDER BY s.id LIMIT 1""")
            if z:
                zeilen_nachbessern(z, programm, ausgabe)
                n += 1
                continue
            r = eins("""SELECT s.id, s.datei, s.stimme, st.titel FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                        WHERE s.omr_status='wartet' AND st.geloescht IS NULL
                        ORDER BY s.geprueft DESC, s.id LIMIT 1""")
            if not r:
                break
            db().execute("UPDATE stimmen SET omr_status='laeuft', omr_meldung='' WHERE id=?", (r["id"],))
            db().commit()
            name = None
            try:
                inhalt, hinweis = omr_noten.erkennen(os.path.join(PDF_ORDNER, r["datei"]), programm)
                bericht = None
                try:                                     # Zeilen mit dem Scan vergleichen, auffällige neu erkennen
                    inhalt, bericht = zeilen_abgleich.nachbessern(os.path.join(PDF_ORDNER, r["datei"]), inhalt, programm)
                    hinweis = (hinweis + " " + zeilen_abgleich.kurztext(bericht)).strip()
                except Exception as e:
                    bericht = {"zeilen": [], "hinweis": f"Zeilenabgleich nicht möglich: {e}"[:200]}
                name = uuid.uuid4().hex + ".mxl"
                with open(os.path.join(MXL_ORDNER, name), "wb") as f:
                    f.write(inhalt)
                status, meldung = "fertig", hinweis
                bericht["datei"] = name
            except omr_noten.OmrFehler as e:
                status, meldung, bericht = "fehler", str(e), None
            except Exception as e:                       # nie die ganze Warteschlange anhalten
                status, meldung, bericht = "fehler", f"Unerwarteter Fehler: {e}"[:300], None
            # Stimme könnte inzwischen gelöscht oder von Hand ersetzt worden sein
            if eins("SELECT 1 FROM stimmen WHERE id=? AND omr_status='laeuft'", r["id"]):
                db().execute("""UPDATE stimmen SET omr_status=?, omr_meldung=?, musicxml=COALESCE(?, musicxml),
                                musicxml_pruefung=CASE WHEN ? IS NULL THEN musicxml_pruefung ELSE '' END,
                                musicxml_notiz=CASE WHEN ? IS NULL THEN musicxml_notiz ELSE '' END,
                                musicxml_original=CASE WHEN ? IS NULL THEN musicxml_original ELSE NULL END,
                                musicxml_zeilen=COALESCE(?, musicxml_zeilen) WHERE id=?""",
                             (status, meldung, name, name, name, name,
                              json.dumps(bericht, ensure_ascii=False) if bericht else None, r["id"]))
            db().commit()
            musicxml_aufraeumen()
            n += 1
            if ausgabe:
                ausgabe(f"{r['titel']} – {r['stimme'] or '?'}: {OMR_STATUS[status]}{(' – ' + meldung) if meldung else ''}")
        return n
    finally:
        OMR_SPERRE.release()


def zeilen_nachbessern(row, programm, ausgabe=None):
    """Auftrag 'zeilen': für eine schon erkannte Stimme auffällige Zeilen neu erkennen und einsetzen."""
    db().execute("UPDATE stimmen SET omr_status='laeuft' WHERE id=?", (row["id"],))
    db().commit()
    vorher_status = "manuell" if (row["omr_meldung"] or "").startswith("Im Browser") else "fertig"
    name, bericht, meldung = None, None, ""
    try:
        with open(os.path.join(MXL_ORDNER, row["musicxml"]), "rb") as f:
            inhalt = f.read()
        neu, bericht = zeilen_abgleich.nachbessern(os.path.join(PDF_ORDNER, row["datei"]), inhalt, programm)
        meldung = zeilen_abgleich.kurztext(bericht)
        if neu is not inhalt:
            name = uuid.uuid4().hex + ".mxl"
            with open(os.path.join(MXL_ORDNER, name), "wb") as f:
                f.write(neu)
        bericht["datei"] = name or row["musicxml"]
    except Exception as e:
        meldung = f"Zeilenabgleich fehlgeschlagen: {e}"[:300]
    if eins("SELECT 1 FROM stimmen WHERE id=? AND omr_status='laeuft' AND musicxml=?", row["id"], row["musicxml"]):
        if name:
            db().execute("""UPDATE stimmen SET musicxml_original=COALESCE(musicxml_original, musicxml), musicxml=?,
                            musicxml_pruefung='' WHERE id=?""", (name, row["id"]))
        db().execute("UPDATE stimmen SET omr_status=?, omr_meldung=?, musicxml_zeilen=COALESCE(?, musicxml_zeilen) WHERE id=?",
                     (vorher_status, meldung, json.dumps(bericht, ensure_ascii=False) if bericht else None, row["id"]))
    else:
        db().execute("UPDATE stimmen SET omr_status=? WHERE id=? AND omr_status='laeuft'", (vorher_status, row["id"]))
    db().commit()
    musicxml_aufraeumen()
    if ausgabe:
        ausgabe(f"Stimme {row['id']}: {meldung}")


def zeilen_bericht(row):
    """Zeilenabgleich für die aktuelle MusicXML einer Stimme (gespeichert oder neu berechnet, ohne Audiveris)."""
    if not row["musicxml"]:
        return None
    try:
        bericht = json.loads(row["musicxml_zeilen"] or "null")
    except ValueError:
        bericht = None
    if bericht and bericht.get("datei") == row["musicxml"]:
        return bericht
    try:
        with open(os.path.join(MXL_ORDNER, row["musicxml"]), "rb") as f:
            inhalt = f.read()
        bericht = zeilen_abgleich._zusammenfassen(zeilen_abgleich.abgleichen(os.path.join(PDF_ORDNER, row["datei"]), inhalt))
    except Exception as e:
        bericht = {"zeilen": [], "hinweis": f"Zeilenabgleich nicht möglich: {e}"[:200], "nachgebessert": 0, "abweichend": 0}
    bericht["datei"] = row["musicxml"]
    db().execute("UPDATE stimmen SET musicxml_zeilen=? WHERE id=?", (json.dumps(bericht, ensure_ascii=False), row["id"]))
    db().commit()
    return bericht


def omr_im_hintergrund():
    def lauf():
        with app.app_context():
            omr_verarbeiten()
    threading.Thread(target=lauf, daemon=True, name="omr").start()


@app.route("/omr/starten", methods=["POST"])
@archivar_noetig
@funktion_noetig("omr")
def omr_starten():
    if request.form.get("aktion") == "fehler_neu":       # fehlgeschlagene Stimmen noch einmal versuchen
        n = db().execute("UPDATE stimmen SET omr_status='wartet', omr_meldung='' WHERE omr_status='fehler'").rowcount
        db().commit()
        flash(f"{n} fehlgeschlagene Stimme(n) werden noch einmal erkannt.", "ok")
    stand = omr_stand()
    if not stand["programm"]:
        flash("Die Notenerkennung (Audiveris) ist auf diesem Server nicht installiert.", "fehler")
    elif stand["aktiv"]:
        flash("Die Notenerkennung läuft bereits.", "ok")
    elif not stand["wartet"]:
        flash("Keine Stimmen warten auf die Notenerkennung.", "ok")
    else:
        omr_im_hintergrund()
        flash(f"Notenerkennung gestartet – {stand['wartet']} Stimme(n) werden im Hintergrund verarbeitet.", "ok")
    return redirect(request.form.get("zurueck") or url_for("einlesen"))


@app.route("/stimme/<int:sid>/musicxml", methods=["GET", "POST"])
@login_required
def stimme_musicxml(sid):
    if request.method == "POST":
        if not current_user.ist_archivar:
            abort(403)
        row = eins("SELECT * FROM stimmen WHERE id=?", sid) or abort(404)
        aktion = request.form.get("aktion")
        if aktion == "neu":
            if not funktion("omr"):
                abort(404)
            db().execute("UPDATE stimmen SET omr_status='wartet', omr_meldung='' WHERE id=?", (sid,))
            db().commit()
            flash("Die Stimme wird neu erkannt (im Hintergrund).", "ok")
            if omr_noten.audiveris_finden():
                omr_im_hintergrund()
        elif aktion == "bearbeitet":            # Korrektur-Editor der Vergleichsseite (fetch)
            xml = request.form.get("xml", "")
            inhalt = xml.encode("utf-8")
            if len(inhalt) > 5_000_000 or omr_noten.ist_musicxml(inhalt) != ".musicxml":
                return jsonify({"ok": False, "fehler": "Keine gültige MusicXML."}), 400
            try:
                bericht = omr_noten.pruefbericht(inhalt)
                omr_noten.takte_pruefen(inhalt)
            except Exception:
                return jsonify({"ok": False, "fehler": "Die Datei lässt sich nicht lesen."}), 400
            name = uuid.uuid4().hex + ".musicxml"
            with open(os.path.join(MXL_ORDNER, name), "wb") as fh:
                fh.write(inhalt)
            db().execute("""UPDATE stimmen SET musicxml_original=COALESCE(musicxml_original, musicxml), musicxml=?,
                            omr_status='manuell', omr_meldung=?, musicxml_pruefung='' WHERE id=?""",
                         (name, ("Im Browser korrigiert. " + bericht).strip(), sid))
            db().commit()
            musicxml_aufraeumen()
            return jsonify({"ok": True, "bericht": bericht})
        elif aktion == "original":
            if row["musicxml_original"]:
                db().execute("""UPDATE stimmen SET musicxml=musicxml_original, musicxml_original=NULL, omr_status='fertig',
                                omr_meldung='Erkannte Fassung wiederhergestellt.', musicxml_pruefung='' WHERE id=?""", (sid,))
                db().commit()
                musicxml_aufraeumen()
                flash("Die ursprünglich erkannte Fassung ist wiederhergestellt.", "ok")
        elif aktion == "hochladen":
            f = request.files.get("datei")
            inhalt = f.read() if f else b""
            endung = omr_noten.ist_musicxml(inhalt) if inhalt else None
            if not endung:
                flash("Das ist keine MusicXML-Datei (.mxl oder .musicxml).", "fehler")
            else:
                name = uuid.uuid4().hex + endung
                with open(os.path.join(MXL_ORDNER, name), "wb") as fh:
                    fh.write(inhalt)
                bericht = omr_noten.pruefbericht(inhalt)
                db().execute("""UPDATE stimmen SET musicxml=?, omr_status='manuell', omr_meldung=?,
                                musicxml_pruefung='', musicxml_notiz='', musicxml_original=NULL WHERE id=?""",
                             (name, bericht, sid))
                db().commit()
                musicxml_aufraeumen()
                flash("MusicXML-Datei gespeichert." + (f" {bericht}" if bericht else ""), "ok")
        return redirect(request.form.get("zurueck") or url_for("stimme_bearbeiten", sid=row["id"]))
    row = stimme_mit_zugriff(sid)
    if not row["musicxml"] or not os.path.exists(os.path.join(MXL_ORDNER, row["musicxml"])):
        abort(404)
    endung = os.path.splitext(row["musicxml"])[1]
    name = dateiname_sicher(f"{row['titel']} - {row['stimme'] or 'Stimme'}") + endung
    typ = "application/vnd.recordare.musicxml" if endung == ".mxl" else "application/vnd.recordare.musicxml+xml"
    return send_file(os.path.join(MXL_ORDNER, row["musicxml"]), mimetype=typ, as_attachment=True, download_name=name)


def teile_aus_formular(seiten_gesamt):
    """Liest die Zeilen (Stimme, von, bis) des Aufteilen-Formulars und prüft sie."""
    teile = []
    for stimme, von, bis in zip(request.form.getlist("stimme"), request.form.getlist("von"),
                                request.form.getlist("bis")):
        if not (stimme.strip() or von.strip() or bis.strip()):
            continue
        try:
            von, bis = int(von), int(bis)
        except ValueError:
            raise ValueError("Bitte bei jeder Stimme die Seiten als Zahl angeben.")
        if not 1 <= von <= bis <= seiten_gesamt:
            raise ValueError(f"Ungültiger Seitenbereich {von}–{bis} (die PDF hat {seiten_gesamt} Seiten).")
        teile.append({"stimme": normalisiere_stimme(stimme), "von": von, "bis": bis})
    if not teile:
        raise ValueError("Mindestens eine Stimme angeben.")
    return teile


@app.route("/stimme/<int:sid>/aufteilen", methods=["GET", "POST"])
@archivar_noetig
def aufteilen(sid):
    """Seitenbereiche einer (Sammel-)PDF den einzelnen Stimmen zuordnen – auch für Scans."""
    row = eins("SELECT s.*, st.titel FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id WHERE s.id=?", sid)
    if not row:
        abort(404)
    quelle = row["quelldatei"] or row["datei"]
    gesamt = seitenzahl(quelle)
    if row["quelldatei"]:
        bisher = alle("""SELECT s.* FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                         WHERE s.quelldatei=? AND st.geloescht IS NULL ORDER BY CAST(s.seiten AS INTEGER)""", quelle)
    else:
        bisher = [row]
    if request.method == "POST":
        try:
            teile = teile_aus_formular(gesamt)
        except ValueError as e:
            flash(str(e), "fehler")
            return redirect(url_for("aufteilen", sid=sid))
        alte_dateien = [r["datei"] for r in bisher]
        for r in bisher:
            db().execute("DELETE FROM stimmen WHERE id=?", (r["id"],))
        for t in teile:
            db().execute("""INSERT INTO stimmen(stueck_id, stimme, datei, originalname, rohtext, quelle, geprueft,
                            quelldatei, seiten) VALUES(?,?,?,?,?,?,1,?,?)""",
                         (row["stueck_id"], t["stimme"], pdf_teil_speichern(quelle, t["von"], t["bis"]),
                          f"{row['originalname'].split(' (S. ')[0]} (S. {t['von']}–{t['bis']})",
                          row["rohtext"], row["quelle"], quelle, f"{t['von']}-{t['bis']}"))
        # Seiten, die keiner Stimme zugeordnet sind, nicht verlieren: als eigene Stimme in den Papierkorb
        belegt = {n for t in teile for n in range(t["von"], t["bis"] + 1)}
        for z in alle("""SELECT s.seiten FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                         WHERE s.quelldatei=? AND st.geloescht IS NOT NULL""", quelle):   # schon im Papierkorb
            try:
                von, bis = (int(x) for x in (z["seiten"] or "").split("-"))
                belegt |= set(range(von, bis + 1))
            except ValueError:
                pass
        frei, bereiche = [n for n in range(1, gesamt + 1) if n not in belegt], []
        for n in frei:
            if bereiche and bereiche[-1][1] == n - 1:
                bereiche[-1][1] = n
            else:
                bereiche.append([n, n])
        for von, bis in bereiche:
            rest = db().execute("""INSERT INTO stimmen(stueck_id, stimme, datei, originalname, rohtext, quelle, geprueft,
                                   quelldatei, seiten) VALUES(?,?,?,?,?,?,1,?,?)""",
                                (row["stueck_id"], f"Nicht zugeordnete Seiten {von}–{bis}" if bis > von
                                 else f"Nicht zugeordnete Seite {von}", pdf_teil_speichern(quelle, von, bis),
                                 f"{row['originalname'].split(' (S. ')[0]} (S. {von}–{bis})", row["rohtext"],
                                 row["quelle"], quelle, f"{von}-{bis}")).lastrowid
            stimme_in_papierkorb(rest)
        leere_stuecke_entfernen()
        db().commit()
        dateien_loeschen_falls_unbenutzt(alte_dateien)
        gesamt_pdfs_speichern([row["stueck_id"]] + [r["stueck_id"] for r in bisher])
        flash(f"In {len(teile)} Stimme(n) aufgeteilt." + (
            f" {len(frei)} nicht zugeordnete Seite(n) liegen im Papierkorb." if frei else ""), "ok")
        return redirect(url_for("stueck", stid=row["stueck_id"]))
    if row["quelldatei"]:
        vorschlag = [{"stimme": r["stimme"], "von": int(r["seiten"].split("-")[0]),
                      "bis": int(r["seiten"].split("-")[1])} for r in bisher]
    else:
        _, vorschlag = analysiere_sammel_pdf(os.path.join(PDF_ORDNER, quelle), row["originalname"] or "")
        if len(vorschlag) == 1:
            vorschlag[0]["stimme"] = row["stimme"]
    return render_template("aufteilen.html", s=row, gesamt=gesamt, teile=vorschlag,
                           bekannte=bekannte_stimmen(), andere=len({r["stueck_id"] for r in bisher}) > 1)


@app.route("/stimme/<int:sid>/quelle")
@archivar_noetig
def quelle_pdf(sid):
    row = eins("SELECT * FROM stimmen WHERE id=?", sid)
    if not row:
        abort(404)
    return send_file(os.path.join(PDF_ORDNER, row["quelldatei"] or row["datei"]), mimetype="application/pdf")


@app.route("/stueck/<int:stid>", methods=["GET", "POST"])
@archivar_noetig
def stueck(stid):
    st = eins("SELECT * FROM stuecke WHERE id=?", stid)
    if not st:
        abort(404)
    if request.method == "POST":
        titel = request.form.get("titel", "").strip() or st["titel"]
        komp = request.form.get("komponist", "").strip()
        arr = request.form.get("arrangeur", "").strip()
        notiz = request.form.get("notiz", "").strip()
        anderes = eins("SELECT * FROM stuecke WHERE tkey(titel)=? AND id<>? AND geloescht IS NULL",
                       titel_schluessel(titel), stid)
        if anderes:  # gleicher Titel existiert schon -> zusammenführen
            db().execute("UPDATE stimmen SET stueck_id=? WHERE stueck_id=?", (anderes["id"], stid))
            db().execute("""INSERT OR IGNORE INTO mappe_stuecke(mappe_id, stueck_id, position)
                            SELECT mappe_id, ?, position FROM mappe_stuecke WHERE stueck_id=?""", (anderes["id"], stid))
            db().execute("UPDATE stuecke SET komponist=?, arrangeur=?, notiz=? WHERE id=?",
                         (komp or anderes["komponist"], arr or anderes["arrangeur"], notiz or anderes["notiz"], anderes["id"]))
            db().execute("DELETE FROM stuecke WHERE id=?", (stid,))
            db().commit()
            flash(f"Mit dem vorhandenen Stück „{anderes['titel']}“ zusammengeführt.", "ok")
            return redirect(url_for("stueck", stid=anderes["id"]))
        db().execute("UPDATE stuecke SET titel=?, komponist=?, arrangeur=?, notiz=? WHERE id=?",
                     (titel, komp, arr, notiz, stid))
        db().commit()
        flash("Stück gespeichert.", "ok")
        return redirect(url_for("stueck", stid=stid))
    stimmen = sortiert(alle("SELECT * FROM stimmen WHERE stueck_id=?", stid))
    in_mappen = alle("""SELECT m.* FROM mappen m JOIN mappe_stuecke ms ON ms.mappe_id=m.id
                        WHERE ms.stueck_id=? ORDER BY m.name""", stid)
    mappen = alle("SELECT * FROM mappen ORDER BY name")
    doppelt = {stimme_schluessel(x) for x in doppelte_stimmen(stid)}
    return render_template("stueck.html", st=st, stimmen=stimmen, in_mappen=in_mappen, mappen=mappen,
                           doppelt=doppelt, schluessel=stimme_schluessel)


@app.route("/stueck/<int:stid>/alle.pdf")
@kapellmeister_noetig
def stueck_gesamt_pdf(stid):
    """Alle Stimmen eines Stücks in fester Reihenfolge als eine PDF."""
    st = eins("SELECT * FROM stuecke WHERE id=?", stid)
    if not st:
        abort(404)
    if current_user.ist_kapellmeister and not eins("SELECT 1 FROM mappe_stuecke WHERE stueck_id=?", stid):
        abort(403)
    name = gesamt_pdf_speichern(stid) or abort(404)
    return send_file(os.path.join(PDF_ORDNER, name), mimetype="application/pdf", as_attachment=bool(request.args.get("download")),
                     download_name=dateiname_sicher(st["titel"]) + " - alle Stimmen.pdf")


# ---- Ausgewählte Stücke auftrennen und als eine sortierte PDF speichern -------------------------------
# Namen werden dabei nicht neu erkannt: nur Stimmen, in denen mehrere Stimmen einer Sammel-PDF stecken,
# werden aufgeteilt; die neuen Stimmen kommen zum Prüfen.
AUFTRENNEN = {"laeuft": False, "fertig": 0, "gesamt": 0, "neu": 0}
AUFTRENNEN_SPERRE = threading.Lock()


def _ohne_junior(name):
    return re.sub(r"(?i)junior[- ]?\s*", "", name or "").strip()


def _sammel_auftrennen(quelle, zeilen, stueck_id, alte_dateien):
    """Stimmen einer Sammel-PDF auftrennen, in denen mehrere Stimmen stecken – nur wenn die Erkennung genau in die
    bisherige Aufteilung passt und der Name zur ersten Seite gehört (sonst war es Handarbeit, z.B. "Trompeten 1+2")."""
    pfad = os.path.join(PDF_ORDNER, quelle)
    if not os.path.exists(pfad):
        return 0
    basis = (zeilen[0]["originalname"] or "").split(" (S. ")[0]
    try:
        _, teile = analysiere_sammel_pdf(pfad, basis)
    except Exception:
        return 0
    neu = 0
    for z in zeilen:
        try:
            von, bis = (int(x) for x in (z["seiten"] or "").split("-"))
        except ValueError:
            continue
        innen = [t for t in teile if t["von"] >= von and t["bis"] <= bis]
        if (len(innen) < 2 or innen[0]["von"] != von or innen[-1]["bis"] != bis
                or any(a["bis"] + 1 != b["von"] for a, b in zip(innen, innen[1:]))):
            continue
        erster = innen[0]
        if not (z["stimme"] and gleiche_stimme(_ohne_junior(z["stimme"]), _ohne_junior(erster["stimme"]))):
            continue
        # Die erste Stimme bleibt die bisherige (Name, Notizen, Auswahl der Musikanten), nur mit weniger Seiten.
        alte_dateien.append(z["datei"])
        db().execute("""UPDATE stimmen SET datei=?, seiten=?, originalname=?, musicxml=NULL, musicxml_original=NULL,
                        musicxml_zeilen=NULL, musicxml_pruefung='', omr_status='wartet', omr_meldung='' WHERE id=?""",
                     (pdf_teil_speichern(quelle, erster["von"], erster["bis"]), f"{erster['von']}-{erster['bis']}",
                      f"{basis} (S. {erster['von']}–{erster['bis']})", z["id"]))
        db().execute("DELETE FROM notizen WHERE stimme_id=? AND seite>?", (z["id"], erster["bis"] - erster["von"] + 1))
        for t in innen[1:]:
            db().execute("""INSERT INTO stimmen(stueck_id, stimme, datei, originalname, rohtext, quelle, geprueft,
                            quelldatei, seiten) VALUES(?,?,?,?,?,?,0,?,?)""",
                         (stueck_id, normalisiere_stimme(t["stimme"]), pdf_teil_speichern(quelle, t["von"], t["bis"]),
                          f"{basis} (S. {t['von']}–{t['bis']})", z["rohtext"], z["quelle"], quelle,
                          f"{t['von']}-{t['bis']}"))
            neu += 1
    return neu


def gesamt_pdf_speichern(stid):
    """Eine PDF je Stück: alle Stimmen in Partiturordnung. Jede Stimme verweist darauf (quelldatei + Seiten),
    die ursprünglichen Scan-Dateien werden danach nicht mehr gebraucht und gelöscht. Neu gebaut, sobald sich
    eine Stimme ändert (Name, Datei, hinzugekommen, gelöscht). Gibt den Dateinamen zurück."""
    st = eins("SELECT * FROM stuecke WHERE id=?", stid)
    stimmen = sortiert(alle("SELECT * FROM stimmen WHERE stueck_id=?", stid))
    if not st or not stimmen:
        return None
    schluessel = hashlib.sha1("|".join(f"{s['id']}:{s['datei']}:{s['stimme']}" for s in stimmen).encode()).hexdigest()
    name = st["gesamt_datei"]
    if not (st["gesamt_schluessel"] == schluessel and name and os.path.exists(os.path.join(PDF_ORDNER, name))):
        writer = PdfWriter()
        for s in stimmen:
            writer.append(os.path.join(PDF_ORDNER, s["datei"]), outline_item=s["stimme"] or "Stimme")
        name = uuid.uuid4().hex + ".pdf"
        with open(os.path.join(PDF_ORDNER, name), "wb") as f:
            writer.write(f)
        db().execute("UPDATE stuecke SET gesamt_datei=?, gesamt_schluessel=? WHERE id=?", (name, schluessel, stid))
    # Stimmen auf ihre Seiten in der Stück-PDF verweisen lassen. Ein Scan, dessen Seiten nicht alle in Stimmen
    # stecken (z.B. falsch aufgeteilt), bleibt die Quelle dieser Stimmen – sonst gingen Seiten verloren.
    unvollstaendig = set()
    for quelle in {s["quelldatei"] for s in stimmen if s["quelldatei"] and s["quelldatei"] != name}:
        abgedeckt = set()
        for z in alle("SELECT seiten FROM stimmen WHERE quelldatei=?", quelle):
            try:
                von, bis = (int(x) for x in (z["seiten"] or "").split("-"))
                abgedeckt |= set(range(von, bis + 1))
            except ValueError:
                pass
        if abgedeckt != set(range(1, seitenzahl(quelle) + 1)):
            unvollstaendig.add(quelle)
    alte, seite = [st["gesamt_datei"]], 1
    beschriftung = dateiname_sicher(st["titel"]) + " - alle Stimmen.pdf"
    for s in stimmen:
        n = seitenzahl(s["datei"])
        seiten = f"{seite}-{seite + n - 1}"
        if s["quelldatei"] in unvollstaendig:
            seite += n
            continue
        if s["quelldatei"] != name or s["seiten"] != seiten:
            alte.append(s["quelldatei"])
            db().execute("UPDATE stimmen SET quelldatei=?, seiten=?, originalname=? WHERE id=?",
                         (name, seiten, f"{beschriftung} (S. {seite}–{seite + n - 1})", s["id"]))
        seite += n
    db().commit()
    dateien_loeschen_falls_unbenutzt([a for a in alte if a and a != name])   # alte Scans, frühere Stück-PDF
    return name


def gesamt_pdfs_speichern(stueck_ids):
    for stid in {i for i in stueck_ids if i}:
        try:
            gesamt_pdf_speichern(stid)
        except Exception as e:                 # beschädigte Datei o.ä.: Speichern der Stimmen nicht verhindern
            app.logger.warning("Stück-PDF %s nicht gespeichert: %s", stid, e)


def stueck_auftrennen(stid):
    """Sammel-PDFs des Stücks auftrennen und die sortierte Gesamt-PDF speichern; gibt die Zahl neuer Stimmen zurück."""
    neu, alte_dateien, gruppen = 0, [], {}
    for z in alle("SELECT * FROM stimmen WHERE stueck_id=? ORDER BY id", stid):
        if z["quelldatei"]:
            gruppen.setdefault(z["quelldatei"], []).append(z)
    for quelle, gruppe in gruppen.items():
        if not eins("SELECT 1 FROM stimmen WHERE quelldatei=? AND stueck_id<>?", quelle, stid):
            neu += _sammel_auftrennen(quelle, gruppe, stid, alte_dateien)
    db().commit()
    dateien_loeschen_falls_unbenutzt(alte_dateien)
    gesamt_pdf_speichern(stid)
    return neu


def stuecke_auftrennen(ids):
    """Mehrere Stücke nacheinander (im Hintergrund)."""
    with AUFTRENNEN_SPERRE:
        if AUFTRENNEN["laeuft"]:
            return False
        AUFTRENNEN.update(laeuft=True, fertig=0, gesamt=len(ids), neu=0)
    try:
        with app.app_context():
            for stid in ids:
                if eins("SELECT 1 FROM stuecke WHERE id=? AND geloescht IS NULL", stid):
                    AUFTRENNEN["neu"] += stueck_auftrennen(stid)
                AUFTRENNEN["fertig"] += 1
            if AUFTRENNEN["neu"] and funktion("omr") and omr_noten.audiveris_finden():
                omr_im_hintergrund()
        return True
    finally:
        AUFTRENNEN["laeuft"] = False


@app.route("/stueck/<int:stid>/auftrennen", methods=["POST"])
@archivar_noetig
def stueck_auftrennen_route(stid):
    eins("SELECT 1 FROM stuecke WHERE id=?", stid) or abort(404)
    n = stueck_auftrennen(stid)
    flash(f"{n} Stimme(n) zusätzlich aufgetrennt – bitte unter Prüfen kontrollieren. Sortierte PDF gespeichert." if n
          else "Nichts weiter aufzutrennen. Sortierte PDF mit allen Stimmen gespeichert.", "ok")
    return redirect(url_for("stueck", stid=stid))


@app.route("/archiv/auftrennen", methods=["POST"])
@archivar_noetig
def archiv_auftrennen():
    ids = request.form.getlist("stueck_ids", type=int)
    if not ids:
        flash("Bitte zuerst Stücke anhaken.", "fehler")
    elif AUFTRENNEN["laeuft"]:
        flash("Es werden gerade schon Stücke aufgetrennt.", "ok")
    else:
        threading.Thread(target=stuecke_auftrennen, args=(ids,), daemon=True, name="auftrennen").start()
        flash(f"{len(ids)} Stück(e) werden im Hintergrund aufgetrennt und sortiert gespeichert. "
              "Neu aufgetrennte Stimmen erscheinen unter Prüfen.", "ok")
    return redirect(url_for("archiv"))


@app.route("/stueck/<int:stid>/loeschen", methods=["POST"])
@archivar_noetig
def stueck_loeschen(stid):
    st = eins("SELECT * FROM stuecke WHERE id=? AND geloescht IS NULL", stid)
    if st:
        n = eins("SELECT COUNT(*) n FROM stimmen WHERE stueck_id=?", stid)["n"]
        stueck_in_papierkorb(stid)
        db().commit()
        flash(f"Stück „{st['titel']}“ mit {n} Stimme(n) in den Papierkorb gelegt.", "ok")
    return redirect(url_for("archiv"))


# --------------------------------------------------------------------------- Papierkorb

def stueck_in_papierkorb(stid):
    """Stück ausblenden statt löschen. Die Mappen, in denen es war, werden gemerkt und beim
    Wiederherstellen wieder befüllt; Musikanten und Kapellmeister sehen es sofort nicht mehr."""
    mappen = [[r["mappe_id"], r["position"]] for r in alle(
        "SELECT mappe_id, position FROM mappe_stuecke WHERE stueck_id=?", stid)]
    db().execute("""UPDATE stuecke SET geloescht=CURRENT_TIMESTAMP, geloescht_von=?, geloescht_mappen=?
                    WHERE id=?""", (current_user.name, json.dumps(mappen), stid))
    db().execute("DELETE FROM mappe_stuecke WHERE stueck_id=?", (stid,))
    db().execute("""UPDATE auftritt SET aktiv=0, version=version+1, geaendert=CURRENT_TIMESTAMP
                    WHERE stueck_id=? AND aktiv=1""", (stid,))


def stimme_in_papierkorb(sid):
    """Einzelne Stimme in den Papierkorb: Sie kommt in einen eigenen, gelöschten Eintrag, der sich
    merkt, aus welchem Stück sie stammt. Ist es die letzte Stimme, wandert das ganze Stück hinein."""
    row = eins("SELECT s.*, st.titel, st.komponist, st.arrangeur FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id "
               "WHERE s.id=?", sid)
    if not row:
        return
    if eins("SELECT COUNT(*) n FROM stimmen WHERE stueck_id=?", row["stueck_id"])["n"] <= 1:
        stueck_in_papierkorb(row["stueck_id"])
        return
    neu = db().execute("""INSERT INTO stuecke(titel, komponist, arrangeur, geloescht, geloescht_von,
                          geloescht_mappen, geloescht_aus) VALUES(?,?,?,CURRENT_TIMESTAMP,?,'[]',?)""",
                       (row["titel"], row["komponist"], row["arrangeur"], current_user.name,
                        row["stueck_id"])).lastrowid
    db().execute("UPDATE stimmen SET stueck_id=? WHERE id=?", (neu, sid))


def wiederherstellen(stid):
    """Gibt die Stück-ID zurück, unter der die Noten jetzt wieder im Archiv stehen."""
    st = eins("SELECT * FROM stuecke WHERE id=? AND geloescht IS NOT NULL", stid)
    if not st:
        return None
    ziel = None
    if st["geloescht_aus"]:
        r = eins("SELECT id FROM stuecke WHERE id=? AND geloescht IS NULL", st["geloescht_aus"])
        ziel = r["id"] if r else None
    if not ziel:    # inzwischen neu eingelesen? -> zusammenführen statt doppelt anlegen
        r = eins("SELECT id FROM stuecke WHERE tkey(titel)=? AND id<>? AND geloescht IS NULL",
                 titel_schluessel(st["titel"]), stid)
        ziel = r["id"] if r else None
    mappen = json.loads(st["geloescht_mappen"] or "[]")
    if ziel:
        db().execute("UPDATE stimmen SET stueck_id=? WHERE stueck_id=?", (ziel, stid))
        db().execute("DELETE FROM stuecke WHERE id=?", (stid,))
    else:
        ziel = stid
        db().execute("""UPDATE stuecke SET geloescht=NULL, geloescht_von=NULL, geloescht_mappen=NULL,
                        geloescht_aus=NULL WHERE id=?""", (stid,))
    for mid, pos in mappen:
        db().execute("""INSERT OR IGNORE INTO mappe_stuecke(mappe_id, stueck_id, position)
                        SELECT ?, ?, ? WHERE EXISTS(SELECT 1 FROM mappen WHERE id=?)""", (mid, ziel, pos, mid))
    return ziel


def endgueltig_loeschen(stid):
    rows = alle("SELECT datei, quelldatei FROM stimmen WHERE stueck_id=?", stid)
    gesamt = eins("SELECT gesamt_datei FROM stuecke WHERE id=?", stid)
    db().execute("DELETE FROM stimmen WHERE stueck_id=?", (stid,))
    db().execute("DELETE FROM stuecke WHERE id=? AND geloescht IS NOT NULL", (stid,))
    return [r["datei"] for r in rows] + [r["quelldatei"] for r in rows] + [gesamt and gesamt["gesamt_datei"]]


@app.route("/papierkorb", methods=["GET", "POST"])
@archivar_noetig
def papierkorb():
    if request.method == "POST":
        aktion = request.form.get("aktion")
        stid = request.form.get("stueck_id", type=int)
        if aktion == "wiederherstellen" and stid:
            ziel = wiederherstellen(stid)
            db().commit()
            if ziel:
                st = eins("SELECT titel FROM stuecke WHERE id=?", ziel)
                flash(f"„{st['titel']}“ wiederhergestellt.", "ok")
                return redirect(url_for("stueck", stid=ziel))
        elif aktion in ("endgueltig", "leeren"):
            if not current_user.ist_admin:
                abort(403)
            ids = [stid] if aktion == "endgueltig" else \
                [r["id"] for r in alle("SELECT id FROM stuecke WHERE geloescht IS NOT NULL")]
            dateien = []
            for i in ids:
                dateien += endgueltig_loeschen(i)
            db().commit()
            dateien_loeschen_falls_unbenutzt(dateien)
            flash(f"{len(ids)} Eintrag/Einträge endgültig gelöscht.", "ok")
        return redirect(url_for("papierkorb"))
    eintraege = []
    for st in alle("SELECT * FROM stuecke WHERE geloescht IS NOT NULL ORDER BY geloescht DESC, id DESC"):
        herkunft = eins("SELECT titel, geloescht FROM stuecke WHERE id=?", st["geloescht_aus"]) \
            if st["geloescht_aus"] else None
        eintraege.append({"st": st, "stimmen": sortiert(alle("SELECT * FROM stimmen WHERE stueck_id=?", st["id"])),
                          "herkunft": herkunft, "mappen": []})
    for e in eintraege:     # Namen der Mappen, aus denen das Stück entfernt wurde
        ids = [m for m, _ in json.loads(e["st"]["geloescht_mappen"] or "[]")]
        e["mappen"] = [m["name"] for m in alle(
            f"SELECT name FROM mappen WHERE id IN ({','.join('?' * len(ids))}) ORDER BY name", *ids)] if ids else []
    return render_template("papierkorb.html", eintraege=eintraege)


@app.route("/export.csv")
@archivar_noetig
def export_csv():
    puffer = io.StringIO()
    w = csv.writer(puffer, delimiter=";")
    w.writerow(["Titel", "Komponist", "Arrangeur", "Stimme", "Originaldatei", "Geprüft", "Mappen"])
    for r in alle("""SELECT st.titel, st.komponist, st.arrangeur, s.stimme, s.originalname, s.geprueft,
                     (SELECT GROUP_CONCAT(m.name, ', ') FROM mappen m JOIN mappe_stuecke ms ON ms.mappe_id=m.id
                      WHERE ms.stueck_id=st.id) mappen
                     FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id WHERE st.geloescht IS NULL
                     ORDER BY st.titel COLLATE NOCASE, s.stimme"""):
        w.writerow([r["titel"], r["komponist"], r["arrangeur"], r["stimme"], r["originalname"],
                    "ja" if r["geprueft"] else "nein", r["mappen"] or ""])
    return Response("\ufeff" + puffer.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=notenarchiv.csv"})


# --------------------------------------------------------------------------- Mappen

@app.route("/mappen", methods=["GET", "POST"])
@archivar_noetig
def mappen():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if name:
            mid = db().execute("INSERT INTO mappen(name, beschreibung) VALUES(?,?)",
                               (name, request.form.get("beschreibung", "").strip())).lastrowid
            db().commit()
            return redirect(url_for("mappe", mid=mid))
    liste = alle("""SELECT m.*, (SELECT COUNT(*) FROM mappe_stuecke WHERE mappe_id=m.id) stuecke,
                    (SELECT COUNT(*) FROM mappe_freigaben WHERE mappe_id=m.id) freigaben
                    FROM mappen m ORDER BY m.name COLLATE NOCASE""")
    return render_template("mappen.html", mappen=liste)


@app.route("/mappe/<int:mid>", methods=["GET", "POST"])
@archivar_noetig
def mappe(mid):
    m = eins("SELECT * FROM mappen WHERE id=?", mid)
    if not m:
        abort(404)
    if request.method == "POST":
        aktion = request.form.get("aktion")
        stid = request.form.get("stueck_id", type=int)
        if aktion == "hinzufuegen":
            ids = request.form.getlist("stueck_ids", type=int) or ([stid] if stid else [])
            pos = eins("SELECT COALESCE(MAX(position),0) p FROM mappe_stuecke WHERE mappe_id=?", mid)["p"]
            for i in ids:
                pos += 1
                db().execute("INSERT OR IGNORE INTO mappe_stuecke(mappe_id, stueck_id, position) VALUES(?,?,?)",
                             (mid, i, pos))
        elif aktion == "entfernen":
            db().execute("DELETE FROM mappe_stuecke WHERE mappe_id=? AND stueck_id=?", (mid, stid))
        elif aktion in ("hoch", "runter"):
            liste = [r["id"] for r in mappe_stuecke(mid)]
            if stid in liste:
                i = liste.index(stid)
                j = i - 1 if aktion == "hoch" else i + 1
                if 0 <= j < len(liste):
                    liste[i], liste[j] = liste[j], liste[i]
                for p, s in enumerate(liste, 1):
                    db().execute("UPDATE mappe_stuecke SET position=? WHERE mappe_id=? AND stueck_id=?", (p, mid, s))
        elif aktion == "freigaben":
            alt = {r["benutzer_id"]: r["stimme"] or "" for r in alle(
                "SELECT benutzer_id, stimme FROM mappe_freigaben WHERE mappe_id=?", mid)}
            db().execute("DELETE FROM mappe_freigaben WHERE mappe_id=?", (mid,))
            for uid in request.form.getlist("benutzer", type=int):
                stimme = request.form.get(f"stimme_{uid}", "").strip()
                db().execute("INSERT OR IGNORE INTO mappe_freigaben(mappe_id, benutzer_id, stimme) VALUES(?,?,?)",
                             (mid, uid, stimme or None))
                if stimme and stimme != alt.get(uid, ""):
                    # neue Zuweisung gilt: frühere eigene Wahl des Musikanten in dieser Mappe verwerfen
                    db().execute("""DELETE FROM stimmen_wahl WHERE benutzer_id=? AND stueck_id IN
                                    (SELECT stueck_id FROM mappe_stuecke WHERE mappe_id=?)""", (uid, mid))
            flash("Freigaben und Stimmen gespeichert.", "ok")
        elif aktion == "umbenennen":
            name = request.form.get("name", "").strip() or m["name"]
            sortierung = "eigene" if request.form.get("sortierung") == "eigene" else "alphabet"
            if sortierung == "eigene" and m["sortierung"] != "eigene":
                # eigene Reihenfolge startet mit der bisherigen alphabetischen
                for p, st in enumerate(mappe_stuecke(mid), 1):
                    db().execute("UPDATE mappe_stuecke SET position=? WHERE mappe_id=? AND stueck_id=?", (p, mid, st["id"]))
            db().execute("UPDATE mappen SET name=?, beschreibung=?, sortierung=? WHERE id=?",
                         (name, request.form.get("beschreibung", "").strip(), sortierung, mid))
        elif aktion == "loeschen":
            db().execute("DELETE FROM mappen WHERE id=?", (mid,))
            db().commit()
            flash(f"Mappe „{m['name']}“ gelöscht (die Noten bleiben im Archiv).", "ok")
            return redirect(url_for("mappen"))
        db().commit()
        return redirect(url_for("mappe", mid=mid) + ("#freigaben" if aktion == "freigaben" else ""))

    stuecke = mappe_stuecke(mid)
    stimmen = stimmen_je_stueck("""SELECT s.* FROM stimmen s JOIN mappe_stuecke ms ON ms.stueck_id=s.stueck_id
                                   WHERE ms.mappe_id=?""", mid)
    verfuegbar = alle("""SELECT * FROM stuecke WHERE id NOT IN (SELECT stueck_id FROM mappe_stuecke WHERE mappe_id=?)
                         AND geloescht IS NULL ORDER BY titel COLLATE NOCASE""", mid)
    freigegeben = {r["benutzer_id"]: r["stimme"] or "" for r in alle(
        "SELECT benutzer_id, stimme FROM mappe_freigaben WHERE mappe_id=?", mid)}
    musikanten = []
    for b in alle("SELECT * FROM benutzer WHERE rolle IN ('musikant','obmann') ORDER BY name, benutzername"):
        tags = benutzer_instrumente(b["id"])
        fehlend = [st["titel"] for st in stuecke
                   if not any(familie(s["stimme"]) in tags for s in stimmen.get(st["id"], []))]
        musikanten.append({"b": b, "instrumente": tags, "fehlend": fehlend,
                           "optionen": vorgabe_optionen(tags, mid)})
    return render_template("mappe.html", m=m, stuecke=stuecke, stimmen=stimmen, verfuegbar=verfuegbar,
                           musikanten=musikanten, freigegeben=freigegeben)


@app.route("/mappe/<int:mid>/zip")
@login_required
def mappe_zip(mid):
    m = eins("SELECT * FROM mappen WHERE id=?", mid)
    if not m:
        abort(404)
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as z:
        if current_user.sieht_alle_stimmen:
            for nr, st in enumerate(mappe_stuecke(mid), 1):
                for s in sortiert(alle("SELECT * FROM stimmen WHERE stueck_id=?", st["id"])):
                    ordner = dateiname_sicher(s["stimme"] or "Ohne Stimme")
                    z.write(os.path.join(PDF_ORDNER, s["datei"]),
                            f"{ordner}/{nr:02d} {dateiname_sicher(st['titel'])}.pdf")
        else:
            if not eins("SELECT 1 FROM mappe_freigaben WHERE mappe_id=? AND benutzer_id=?", mid, current_user.id):
                abort(403)
            for nr, (st, _kandidaten, s) in enumerate(musikant_stimmen_in_mappe(current_user, mid), 1):
                if s:
                    z.write(os.path.join(PDF_ORDNER, s["datei"]),
                            f"{nr:02d} {dateiname_sicher(st['titel'])} - {dateiname_sicher(s['stimme'])}.pdf")
    puffer.seek(0)
    return send_file(puffer, mimetype="application/zip", as_attachment=True,
                     download_name=dateiname_sicher(m["name"]) + ".zip")


def mappe_musikanten(mid, nur_mit_anmeldung=False):
    """Für die Mappe freigegebene Musikanten mit Instrumenten und Standard-Stimme. Musikanten ohne Anmeldung
    (nicht aktiv) zählen für Besetzung und Druck mit; für Live (wer ist da?) nur die, die sich anmelden können."""
    return alle(f"""SELECT b.*, f.stimme AS standard, f.eigene_stimme AS eigene
                   FROM benutzer b JOIN mappe_freigaben f ON f.benutzer_id=b.id
                   WHERE f.mappe_id=? AND b.rolle IN ('musikant','obmann') {'AND b.aktiv=1' if nur_mit_anmeldung else ''}
                   ORDER BY b.name COLLATE NOCASE, b.benutzername""", mid)


def benutzername_aus(name):
    """Freier Benutzername aus dem Namen, z. B. "Josef Huber" -> "josef.huber" (bei Bedarf "josef.huber2")."""
    roh = unicodedata.normalize("NFKD", name.replace("ß", "ss")).encode("ascii", "ignore").decode().lower()
    basis = re.sub(r"[^a-z0-9]+", ".", roh).strip(".")[:30] or "musikant"
    kandidat, n = basis, 1
    while eins("SELECT 1 FROM benutzer WHERE benutzername=?", kandidat):
        n += 1
        kandidat = f"{basis}{n}"
    return kandidat


def ohne_anmeldung_anlegen(name, rolle="musikant", benutzername=""):
    """Musikant, der sich nicht anmeldet (kein Passwort, nicht aktiv) – zählt in Mappen und beim Drucken."""
    bn = benutzername or benutzername_aus(name)
    return db().execute("INSERT INTO benutzer(benutzername, name, passwort, rolle, aktiv, passwort_aendern) "
                        "VALUES(?,?,?,?,0,1)",
                        (bn, name, generate_password_hash(secrets.token_urlsafe(24)), rolle)).lastrowid


@app.route("/mappe/<int:mid>/besetzung", methods=["GET", "POST"])
@archivar_noetig
def besetzung(mid):
    """Wer spielt welche Stimme – Standard der Mappe und Abweichungen je Stück."""
    m = eins("SELECT * FROM mappen WHERE id=?", mid)
    if not m:
        abort(404)
    stuecke = mappe_stuecke(mid)
    leute = mappe_musikanten(mid)
    if request.method == "POST":
        geaendert = 0
        for b in leute:
            standard = request.form.get(f"standard_{b['id']}", "").strip()
            if standard != (b["standard"] or ""):
                # neue Festlegung des Archivars ersetzt auch einen Tausch, den der Musikant selbst eingestellt hat
                db().execute("UPDATE mappe_freigaben SET stimme=?, eigene_stimme=NULL WHERE mappe_id=? AND benutzer_id=?",
                             (standard or None, mid, b["id"]))
                db().execute("""DELETE FROM stimmen_wahl WHERE benutzer_id=? AND stueck_id IN
                                (SELECT stueck_id FROM mappe_stuecke WHERE mappe_id=?)""", (b["id"], mid))
                geaendert += 1
            for st in stuecke:
                feld = f"s_{st['id']}_{b['id']}"
                if feld not in request.form:
                    continue
                neu = request.form.get(feld, "").strip()
                alt = eins("SELECT stimme FROM stueck_besetzung WHERE stueck_id=? AND benutzer_id=?", st["id"], b["id"])
                if neu == (alt["stimme"] if alt else ""):
                    continue
                if neu:
                    db().execute("INSERT OR REPLACE INTO stueck_besetzung(stueck_id, benutzer_id, stimme) VALUES(?,?,?)",
                                 (st["id"], b["id"], neu))
                else:
                    db().execute("DELETE FROM stueck_besetzung WHERE stueck_id=? AND benutzer_id=?", (st["id"], b["id"]))
                # die neue Festlegung gilt – eine frühere eigene Wahl des Musikanten verwerfen
                db().execute("DELETE FROM stimmen_wahl WHERE benutzer_id=? AND stueck_id=?", (b["id"], st["id"]))
                geaendert += 1
        db().commit()
        flash(f"Besetzung gespeichert ({geaendert} Änderung(en)).", "ok")
        return redirect(url_for("besetzung", mid=mid))

    zeilen = []
    for b in leute:
        tags = benutzer_instrumente(b["id"])
        zellen = []
        for st in stuecke:
            kandidaten = kandidaten_fuer(b["id"], st["id"], tags)
            eigen = eins("SELECT stimme FROM stueck_besetzung WHERE stueck_id=? AND benutzer_id=?", st["id"], b["id"])
            ohne = _treffer(kandidaten, b["eigene"] or b["standard"]) or (kandidaten[0] if kandidaten else None)
            zellen.append({"st": st, "kandidaten": kandidaten, "eigen": eigen["stimme"] if eigen else "",
                           "standard": ohne["stimme"] if ohne else ""})
        zeilen.append({"b": b, "tags": tags, "optionen": vorgabe_optionen(tags, mid), "zellen": zellen})
    return render_template("besetzung.html", m=m, stuecke=stuecke, zeilen=zeilen)


def druck_teile(mid, uid, tags=None):
    """[(stueck, stimme)] – die festgelegte Stimme eines Musikanten für jedes Stück der Mappe."""
    tags = tags if tags is not None else benutzer_instrumente(uid)
    return [(st, festgelegte_stimme(uid, st["id"], mid, tags)) for st in mappe_stuecke(mid)]


def druck_reihenfolge(mid, leute):
    """Musikanten in Partiturordnung ihrer Stimme, wie im Archiv: 1. Posaune, 1. Posaune, 2. Posaune, 1. Bass …
    Maßgeblich ist die Standard-Stimme der Mappe, sonst die erste festgelegte Stimme."""
    liste = []
    for b in leute:
        teile = druck_teile(mid, b["id"])
        haupt = b["eigene"] or b["standard"] or next((x["stimme"] for _, x in teile if x), "")
        liste.append({"b": b, "teile": teile, "stimme": haupt})
    liste.sort(key=lambda x: (sortierschluessel(x["stimme"]), alphabetisch(x["b"]["name"] or x["b"]["benutzername"])))
    return liste


def druck_pdf(mid, leute):
    writer = PdfWriter()
    for x in druck_reihenfolge(mid, leute):
        b, oben = x["b"], None
        for st, s in x["teile"]:
            if not s:
                continue
            start = len(writer.pages)
            writer.append(os.path.join(PDF_ORDNER, s["datei"]), import_outline=False)
            if oben is None:
                oben = writer.add_outline_item(" – ".join(filter(None, [x["stimme"], b["name"] or b["benutzername"]])), start)
            writer.add_outline_item(f"{st['titel']} – {s['stimme']}", start, parent=oben)
    puffer = io.BytesIO()
    if writer.pages:
        writer.write(puffer)
    puffer.seek(0)
    return puffer


@app.route("/mappe/<int:mid>/druck")
@archivar_noetig
def mappe_druck(mid):
    """Druck für die physische Mappe: je Musikant seine festgelegten Stimmen in einer PDF."""
    m = eins("SELECT * FROM mappen WHERE id=?", mid)
    if not m:
        abort(404)
    leute = mappe_musikanten(mid)
    uid = request.args.get("benutzer", type=int)
    art = request.args.get("art", "")
    if uid:
        leute = [b for b in leute if b["id"] == uid]
        if not leute:
            abort(404)
    if art == "zip":
        puffer = io.BytesIO()
        with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as z:
            for nr, x in enumerate(druck_reihenfolge(mid, leute), 1):
                b = x["b"]
                pdf = druck_pdf(mid, [b])
                if pdf.getbuffer().nbytes:
                    name = " - ".join(filter(None, [f"{nr:02d}", x["stimme"], b["name"] or b["benutzername"]]))
                    z.writestr(dateiname_sicher(name) + ".pdf", pdf.read())
        puffer.seek(0)
        return send_file(puffer, mimetype="application/zip", as_attachment=True,
                         download_name=dateiname_sicher(m["name"]) + " - Druck.zip")
    if art == "pdf":
        pdf = druck_pdf(mid, leute)
        if not pdf.getbuffer().nbytes:
            flash("Keine Stimmen zum Drucken gefunden.", "fehler")
            return redirect(url_for("mappe_druck", mid=mid))
        name = m["name"] + (" - " + (leute[0]["name"] or leute[0]["benutzername"]) if uid else " - alle Musikanten")
        return send_file(pdf, mimetype="application/pdf", as_attachment=bool(request.args.get("download")),
                         download_name=dateiname_sicher(name) + ".pdf")
    uebersicht = druck_reihenfolge(mid, leute)
    for x in uebersicht:
        x["seiten"] = sum(seitenzahl(s["datei"]) for _, s in x["teile"] if s)
    return render_template("druck.html", m=m, uebersicht=uebersicht)


# --------------------------------------------------------------------------- Musikanten & Benutzer

@app.route("/musikanten", methods=["GET", "POST"])
@archivar_noetig
def musikanten():
    if request.method == "POST" and request.form.get("aktion") == "neu":
        name = request.form.get("name", "").strip()[:80]
        if not name:
            flash("Bitte einen Namen angeben.", "fehler")
            return redirect(url_for("musikanten"))
        uid = ohne_anmeldung_anlegen(name)
        for t in request.form.getlist("instrumente"):
            if t in instrument_liste():
                db().execute("INSERT OR IGNORE INTO benutzer_instrumente(benutzer_id, instrument) VALUES(?,?)", (uid, t))
        db().commit()
        flash(f"Musikant „{name}“ angelegt (ohne Anmeldung). Du kannst ihn jetzt in Mappen aufnehmen.", "ok")
        return redirect(url_for("musikanten") + f"#m{uid}")
    if request.method == "POST" and request.form.get("aktion") == "loeschen":
        uid = request.form.get("benutzer_id", type=int)
        b = eins("SELECT * FROM benutzer WHERE id=? AND rolle IN ('musikant','obmann') AND aktiv=0", uid)
        if b:       # nur Musikanten ohne Anmeldung – Benutzer mit Anmeldung löscht der Admin unter „Benutzer“
            db().execute("DELETE FROM benutzer WHERE id=?", (uid,))
            db().commit()
            flash(f"Musikant „{b['name'] or b['benutzername']}“ gelöscht.", "ok")
        return redirect(url_for("musikanten"))
    if request.method == "POST":
        uid = request.form.get("benutzer_id", type=int)
        if eins("SELECT 1 FROM benutzer WHERE id=? AND rolle IN ('musikant','obmann')", uid):
            tags = [t for t in request.form.getlist("instrumente") if t in instrument_liste()]
            db().execute("DELETE FROM benutzer_instrumente WHERE benutzer_id=?", (uid,))
            for t in tags:
                db().execute("INSERT OR IGNORE INTO benutzer_instrumente(benutzer_id, instrument) VALUES(?,?)", (uid, t))
            db().commit()
            flash("Instrumente gespeichert.", "ok")
        return redirect(url_for("musikanten") + f"#m{uid}")
    liste = [{"b": b, "instrumente": set(benutzer_instrumente(b["id"])),
              "mappen": [m["name"] for m in alle("""SELECT m.name FROM mappen m JOIN mappe_freigaben f ON f.mappe_id=m.id
                                                   WHERE f.benutzer_id=? ORDER BY m.name COLLATE NOCASE""", b["id"])]}
             for b in alle("SELECT * FROM benutzer WHERE rolle IN ('musikant','obmann') ORDER BY name COLLATE NOCASE, benutzername")]
    vorhanden = {familie(r["stimme"]) for r in alle("SELECT DISTINCT stimme FROM stimmen")}
    return render_template("musikanten.html", liste=liste, familien=instrument_liste(), vorhanden=vorhanden)


@app.route("/instrumente", methods=["GET", "POST"])
@admin_noetig
def instrumente():
    if request.method == "POST":
        aktion = request.form.get("aktion")
        name = request.form.get("name", "").strip()
        namen = instrument_liste()
        if aktion == "hinzufuegen":
            if not name:
                flash("Bitte einen Namen angeben.", "fehler")
            elif name.casefold() in {n.casefold() for n in namen}:
                flash(f"„{name}“ gibt es schon.", "fehler")
            else:
                nach = request.form.get("nach", "")
                pos = (eins("SELECT position FROM instrumente WHERE name=?", nach)["position"] + 1 if nach in namen
                       else eins("SELECT COALESCE(MAX(position),0)+10 p FROM instrumente")["p"])
                db().execute("UPDATE instrumente SET position=position+1 WHERE position>=?", (pos,))
                db().execute("INSERT INTO instrumente(name, position, suchwoerter) VALUES(?,?,?)",
                             (name, pos, request.form.get("suchwoerter", "").strip()))
                flash(f"Instrument „{name}“ hinzugefügt.", "ok")
        elif aktion == "speichern" and name in namen:
            db().execute("UPDATE instrumente SET suchwoerter=? WHERE name=?",
                         (request.form.get("suchwoerter", "").strip(), name))
            flash(f"„{name}“ gespeichert.", "ok")
        elif aktion == "loeschen" and name in namen:
            n = eins("SELECT COUNT(*) n FROM benutzer_instrumente WHERE instrument=?", name)["n"]
            db().execute("DELETE FROM benutzer_instrumente WHERE instrument=?", (name,))
            db().execute("DELETE FROM instrumente WHERE name=?", (name,))
            flash(f"Instrument „{name}“ gelöscht" + (f" (bei {n} Musikant(en) entfernt)." if n else "."), "ok")
        elif aktion in ("hoch", "runter") and name in namen:
            i = namen.index(name)
            j = i - 1 if aktion == "hoch" else i + 1
            if 0 <= j < len(namen):
                namen[i], namen[j] = namen[j], namen[i]
            for p, n in enumerate(namen, 1):
                db().execute("UPDATE instrumente SET position=? WHERE name=?", (p * 10, n))
        db().commit()
        return redirect(url_for("instrumente"))
    rows = alle("SELECT * FROM instrumente ORDER BY position, name")
    nutzung = {r["instrument"]: r["n"] for r in alle(
        "SELECT instrument, COUNT(*) n FROM benutzer_instrumente GROUP BY instrument")}
    stimmen_je = {}
    for r in alle("SELECT stimme FROM stimmen WHERE stimme<>''"):
        f = familie(r["stimme"])
        stimmen_je[f] = stimmen_je.get(f, 0) + 1
    return render_template("instrumente.html", liste=rows, nutzung=nutzung, stimmen_je=stimmen_je,
                           eingebaut=set(FAMILIEN_NAMEN))


@app.route("/benutzer", methods=["GET", "POST"])
@admin_noetig
def benutzer():
    if request.method == "POST":
        bn = request.form.get("benutzername", "").strip()
        pw = request.form.get("passwort", "")
        r = request.form.get("rolle")
        if not pw and r in SPIELER_ROLLEN and (bn or request.form.get("name", "").strip()):
            if bn and eins("SELECT 1 FROM benutzer WHERE benutzername=?", bn):
                flash("Diesen Benutzernamen gibt es schon.", "fehler")
            else:
                name = request.form.get("name", "").strip() or bn
                ohne_anmeldung_anlegen(name, r, bn)
                db().commit()
                flash(f"„{name}“ angelegt – ohne Anmeldung. Zählt in Mappen und beim Drucken mit. "
                      "Gib ihm unter „Musikanten“ seine Instrumente.", "ok")
        elif not bn or len(pw) < 8 or r not in ROLLEN:
            flash("Benutzername, Rolle und Passwort (mind. 8 Zeichen) angeben. Ohne Passwort lassen sich nur "
                  "Musikanten (ohne Anmeldung) anlegen.", "fehler")
        elif eins("SELECT 1 FROM benutzer WHERE benutzername=?", bn):
            flash("Diesen Benutzernamen gibt es schon.", "fehler")
        else:
            db().execute("INSERT INTO benutzer(benutzername, name, passwort, rolle, passwort_aendern) VALUES(?,?,?,?,1)",
                         (bn, request.form.get("name", "").strip(), generate_password_hash(pw), r))
            db().commit()
            flash(f"Benutzer „{bn}“ angelegt." + (" Gib ihm unter „Musikanten“ seine Instrumente."
                                                   if r in SPIELER_ROLLEN else ""), "ok")
        return redirect(url_for("benutzer"))
    return render_template("benutzer.html", liste=alle("SELECT * FROM benutzer ORDER BY rolle, name, benutzername"))


@app.route("/benutzer/<int:uid>", methods=["POST"])
@admin_noetig
def benutzer_aendern(uid):
    b = eins("SELECT * FROM benutzer WHERE id=?", uid)
    if not b:
        abort(404)
    if request.form.get("aktion") == "loeschen":
        if uid == current_user.id:
            flash("Du kannst dich nicht selbst löschen.", "fehler")
        else:
            db().execute("DELETE FROM benutzer WHERE id=?", (uid,))
            db().commit()
            flash(f"Benutzer „{b['benutzername']}“ gelöscht.", "ok")
        return redirect(url_for("benutzer"))
    r = request.form.get("rolle", b["rolle"])
    aktiv = 1 if request.form.get("aktiv") else 0
    if uid == current_user.id and (r != "admin" or not aktiv):
        flash("Du kannst dir die Admin-Rechte nicht selbst entziehen.", "fehler")
        return redirect(url_for("benutzer"))
    if r not in ROLLEN:
        abort(400)
    pw = request.form.get("passwort", "")
    if aktiv and not b["aktiv"] and not pw:
        flash(f"„{b['benutzername']}“ kann sich erst anmelden, wenn du ein Startpasswort vergibst.", "fehler")
        return redirect(url_for("benutzer"))
    db().execute("UPDATE benutzer SET name=?, rolle=?, aktiv=? WHERE id=?",
                 (request.form.get("name", "").strip(), r, aktiv, uid))
    if pw:
        if len(pw) < 8:
            flash("Passwort nicht geändert: mindestens 8 Zeichen.", "fehler")
        else:
            # vom Admin gesetztes Passwort: beim nächsten Anmelden muss ein eigenes vergeben werden
            db().execute("UPDATE benutzer SET passwort=?, passwort_aendern=? WHERE id=?",
                         (generate_password_hash(pw), 0 if uid == current_user.id else 1, uid))
    db().commit()
    flash(f"Benutzer „{b['benutzername']}“ gespeichert.", "ok")
    return redirect(url_for("benutzer"))


# --------------------------------------------------------------------------- Server-Zustand (Admin)

def app_pruefungen():
    """Prüfungen, die die Datenbank brauchen: Notenerkennung, Mail-Abruf, Daten, Benutzer."""
    E = zustand.eintrag
    liste = []
    o = omr_stand()
    if not funktion("omr"):
        liste.append(E("Notenerkennung", "vom Admin ausgeschaltet (Funktionen)", "grau"))
    elif not o["programm"]:
        liste.append(E("Notenerkennung", "Audiveris nicht installiert – keine MusicXML-Dateien", "grau"))
    else:
        text = f"{o['fertig']} erkannt · {o['wartet']} warten" + (" (läuft gerade)" if o["aktiv"] else "") + \
            f" · {o['fehler']} fehlgeschlagen"
        liste.append(E("Notenerkennung", text, "gruen",
                       "Fehlgeschlagene Stimmen kann der Archivar bei der Stimme neu erkennen lassen oder eine "
                       "MusicXML-Datei von Hand hochladen." if o["fehler"] else ""))
    e = einstellungen()
    if not mail_eingerichtet(e):
        liste.append(E("E-Mail-Import", "nicht eingerichtet", "grau"))
    else:
        letzte = eins("SELECT * FROM mail_protokoll ORDER BY id DESC LIMIT 1")
        minuten = mail_intervall(e)
        ampel, hinweis = "gruen", ""
        try:
            alter = (datetime.now() - datetime.strptime(e["mail_zuletzt"] or "", "%d.%m.%Y %H:%M")).total_seconds()
        except ValueError:
            alter = None
        if letzte and not letzte["ok"]:
            ampel, hinweis = "gelb", f"Letzter Abruf meldete: {letzte['text']}"
        elif minuten and (alter is None or alter > max(3 * minuten * 60, 3600)):
            ampel, hinweis = "gelb", "Der automatische Abruf läuft nicht (Postfach-Passwort geändert? Server neu starten?)."
        text = f"zuletzt {e['mail_zuletzt'] or 'noch nie'} · " + (f"alle {minuten} Min." if minuten else "nur von Hand")
        liste.append(E("E-Mail-Import", text, ampel, hinweis))
    zahlen = eins("""SELECT (SELECT COUNT(*) FROM stuecke WHERE geloescht IS NULL) stuecke,
                            (SELECT COUNT(*) FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
                             WHERE st.geloescht IS NULL) stimmen,
                            (SELECT COUNT(*) FROM stuecke WHERE geloescht IS NOT NULL) papierkorb""")
    belegt = zustand.zwischengespeichert("datengroesse", 600, lambda: zustand.ordner_groesse(DATEN))
    liste.append(E("Daten", f"{zahlen['stuecke']} Stücke · {zahlen['stimmen']} Stimmen · "
                            f"{zustand.groesse(os.path.getsize(DB_PFAD))} Datenbank · {zustand.groesse(belegt)} insgesamt"
                            + (f" · {zahlen['papierkorb']} im Papierkorb" if zahlen["papierkorb"] else ""), "gruen"))
    b = eins("""SELECT COUNT(*) n, SUM(aktiv) aktiv, SUM(CASE WHEN aktiv=1 AND passwort_aendern=1 THEN 1 ELSE 0 END) start,
                SUM(CASE WHEN aktiv=1 AND rolle='admin' THEN 1 ELSE 0 END) admins FROM benutzer""")
    liste.append(E("Benutzer", f"{b['aktiv'] or 0} aktiv von {b['n']} · {b['admins'] or 0} Administrator(en)"
                               + (f" · {b['start']} noch mit Startpasswort" if b["start"] else ""),
                   "gruen", "Ehemalige Mitglieder unter „Benutzer“ deaktivieren oder löschen." ))
    return liste


def server_pruefen():
    return zustand.ergebnis(zustand.system_pruefen(DATEN, BASIS) + app_pruefungen())


@app.route("/server")
@admin_noetig
def server_zustand():
    liste, schlimmste = server_pruefen()
    with zustand._sperre:
        zustand._cache["gesamt"] = (time.time(), (liste, schlimmste))
    return render_template("server.html", liste=liste, schlimmste=schlimmste,
                           zeit=datetime.now().strftime("%d.%m.%Y %H:%M:%S"))


# --------------------------------------------------------------------------- Musikant

@app.route("/meine-noten")
@login_required
def meine_noten():
    if current_user.ist_kapellmeister:
        mappen = []
        for m in alle("SELECT * FROM mappen ORDER BY name COLLATE NOCASE"):
            stuecke = []
            for st in mappe_stuecke(m["id"]):
                stimmen = sortiert(alle("SELECT * FROM stimmen WHERE stueck_id=?", st["id"]))
                stuecke.append({"st": st, "stimmen": stimmen,
                                "partitur": [s for s in stimmen if ist_partitur(s["stimme"])]})
            mappen.append((m, stuecke))
        return render_template("kapellmeister.html", mappen=mappen)
    # Die Ansicht holt ihre Daten selbst (offline_daten) – so funktioniert sie mit und ohne Internet gleich
    return render_template("meine_noten.html", instrumente=current_user.instrumente())


def register_kollegen(uid, mappe_id):
    """Andere Musikanten derselben Mappe, die ein Instrument mit uid teilen (gleiches Register)."""
    eigene = set(benutzer_instrumente(uid))
    leute = []
    for b in mappe_musikanten(mappe_id, nur_mit_anmeldung=True):
        gemeinsam = [t for t in benutzer_instrumente(b["id"]) if t in eigene]
        if b["id"] != uid and gemeinsam:
            leute.append({"id": b["id"], "name": b["name"] or b["benutzername"], "instrumente": gemeinsam,
                          "stimme": b["eigene"] or b["standard"] or ""})
    return leute


def wer_spielt(kollegen, mappe_id, stueck_ids=None):
    """{(stueck_id, stimme_id): [Namen]} – welche Stimme die Register-Kollegen je Stück spielen."""
    ergebnis = {}
    ids = stueck_ids if stueck_ids is not None else [st["id"] for st in mappe_stuecke(mappe_id)]
    for k in kollegen:
        tags = benutzer_instrumente(k["id"])
        for stid in ids:
            _, gew = musikant_auswahl(k["id"], stid, tags, mappe_id)
            if gew:
                ergebnis.setdefault((stid, gew["id"]), []).append(k["name"])
    return ergebnis


@app.route("/meine-noten/mappe/<int:mid>/stimme", methods=["POST"])
@login_required
def eigene_standardstimme(mid):
    """Musikant legt seine Standard-Stimme für eine Mappe selbst fest (z.B. Stimmen tauschen)."""
    f = eins("SELECT * FROM mappe_freigaben WHERE mappe_id=? AND benutzer_id=?", mid, current_user.id)
    if not f:
        abort(403)
    neu = request.form.get("stimme", "").strip()
    if neu and neu not in vorgabe_optionen(current_user.instrumente(), mid):
        abort(400)
    if neu == (f["stimme"] or ""):
        neu = ""                                    # wie vom Archivar vorgesehen
    db().execute("UPDATE mappe_freigaben SET eigene_stimme=? WHERE mappe_id=? AND benutzer_id=?",
                 (neu or None, mid, current_user.id))
    # bisherige Wahl je Stück verwerfen, damit die neue Standard-Stimme überall gilt
    db().execute("""DELETE FROM stimmen_wahl WHERE benutzer_id=? AND stueck_id IN
                    (SELECT stueck_id FROM mappe_stuecke WHERE mappe_id=?)""", (current_user.id, mid))
    db().commit()
    if request.form.get("zurueck") == "json":
        return jsonify({"ok": True})
    flash(f"Deine Stimme in dieser Mappe: {neu}." if neu else
          "Deine Stimme ist wieder die vom Archivar vorgesehene.", "ok")
    return redirect(url_for("meine_noten") + f"#mappe{mid}")


@app.route("/meine-noten/mappe/<int:mid>/fuer/<int:uid>")
@login_required
def einspringen(mid, uid):
    """Ein Kollege aus dem Register fehlt: die Mappe mit seinen Stimmen öffnen."""
    if not eins("SELECT 1 FROM mappe_freigaben WHERE mappe_id=? AND benutzer_id=?", mid, current_user.id):
        abort(403)
    kollege = next((k for k in register_kollegen(current_user.id, mid) if k["id"] == uid), None)
    if not kollege:
        abort(403)
    return redirect(url_for("meine_noten") + f"#mappe-{mid}/fuer-{uid}")   # Vertretung in der Mappen-Ansicht


# --------------------------------------------------------------------------- Offline (Web-App)

def notizen_laden(uid, stimme_ids=None):
    """{stimme_id: {seite: {"striche": [...], "zeit": ...}}} – handschriftliche Notizen eines Musikanten."""
    erg = {}
    for r in alle("SELECT * FROM notizen WHERE benutzer_id=?", uid):
        if stimme_ids is None or r["stimme_id"] in stimme_ids:
            try:
                striche = json.loads(r["striche"])
            except ValueError:
                continue
            erg.setdefault(str(r["stimme_id"]), {})[str(r["seite"])] = {"striche": striche, "zeit": r["zeit"]}
    return erg


def pdf_url(stimme):
    # ?v=… ändert sich mit der Datei: so weiß das Gerät, ob seine gespeicherte Fassung noch stimmt
    return url_for("stimme_pdf", sid=stimme["id"], v=stimme["datei"][:12])


@app.route("/offline/daten.json")
@login_required
def offline_daten():
    """Alles, was die Mappen-Ansicht eines Musikanten braucht – online wie offline dieselbe Grundlage.
    Offline gespeichert werden davon die PDFs seiner Stimme je Stück; die anderen Stimmen gibt es online."""
    mappen, fremde = [], {}
    if current_user.spielt:
        tags = current_user.instrumente()
        eigene_tags = set(tags)
        for m in alle("""SELECT m.*, f.stimme AS zugewiesen, f.eigene_stimme AS eigene FROM mappen m
                         JOIN mappe_freigaben f ON f.mappe_id=m.id
                         WHERE f.benutzer_id=? ORDER BY m.name COLLATE NOCASE""", current_user.id):
            kollegen = register_kollegen(current_user.id, m["id"])
            wer = wer_spielt(kollegen, m["id"])
            vertretung = {}                       # {kollege: {stueck: stimme}} – seine Stimmen zum Einspringen
            for k in kollegen:
                ktags = benutzer_instrumente(k["id"])
                for st in mappe_stuecke(m["id"]):
                    _, gew = musikant_auswahl(k["id"], st["id"], ktags, m["id"])
                    if gew and familie(gew["stimme"]) in eigene_tags:
                        vertretung.setdefault(k["id"], {})[st["id"]] = gew["id"]
            stuecke = []
            for st, kandidaten, gew in musikant_stimmen_in_mappe(current_user, m["id"]):
                wahl = eins("SELECT 1 FROM stimmen_wahl WHERE benutzer_id=? AND stueck_id=?", current_user.id, st["id"])
                stuecke.append({
                    "id": st["id"], "titel": st["titel"], "komponist": st["komponist"] or "",
                    "arrangeur": st["arrangeur"] or "",
                    "stimme": gew["stimme"] if gew else None, "stimme_id": gew["id"] if gew else None,
                    "pdf": pdf_url(gew) if gew else None, "selbst_gewaehlt": bool(wahl),
                    "kandidaten": [{"id": k["id"], "stimme": k["stimme"] or "?", "pdf": pdf_url(k),
                                    "musicxml": url_for("stimme_musicxml", sid=k["id"]) if k["musicxml"] else None,
                                    "wer": wer.get((st["id"], k["id"]), [])} for k in kandidaten],
                    "vertretung": {str(uid): v[st["id"]] for uid, v in vertretung.items() if st["id"] in v}})
            mappen.append({"id": m["id"], "name": m["name"], "beschreibung": m["beschreibung"] or "",
                           "zugewiesen": m["zugewiesen"] or "", "eigene": m["eigene"] or "",
                           "optionen": vorgabe_optionen(tags, m["id"]),
                           "kollegen": [{"id": k["id"], "name": k["name"], "stimme": k["stimme"]}
                                        for k in kollegen if k["id"] in vertretung],
                           "stuecke": stuecke})
            # Notizen der Kollegen – nur auf den Stimmen, die man für sie spielen würde, und nur zum Ansehen
            for uid, v in vertretung.items():
                n = notizen_laden(uid, set(v.values()))
                if n:
                    fremde.setdefault(str(uid), {}).update(n)
    antwort = jsonify({"benutzer": current_user.id, "name": current_user.name,
                       "instrumente": current_user.instrumente() if current_user.spielt else [],
                       "stand": datetime.now().isoformat(timespec="seconds"), "mappen": mappen,
                       "notizen": notizen_laden(current_user.id)
                       if current_user.spielt and funktion("notizen") else {},
                       "fremde_notizen": fremde if funktion("notizen") else {},
                       "funktionen": {"notizen": funktion("notizen")}})
    antwort.headers["Cache-Control"] = "no-store"
    return antwort


@app.route("/notizen", methods=["POST"])
@login_required
@funktion_noetig("notizen")
def notiz_speichern():
    """Handschriftliche Notizen einer Seite speichern (nur für den Musikanten selbst, nicht im Archiv).
    Wer offline geschrieben hat, schickt sie später – gewinnt der jüngere Stand."""
    d = request.get_json(silent=True) or {}
    try:
        sid, seite, zeit = int(d.get("stimme_id")), int(d.get("seite")), float(d.get("zeit") or time.time())
    except (TypeError, ValueError):
        abort(400)
    striche = d.get("striche")
    if not isinstance(striche, list) or not 1 <= seite <= 999:
        abort(400)
    stimme_mit_zugriff(sid)
    text = json.dumps(striche, separators=(",", ":"))
    if len(text) > 2_000_000:
        abort(413)
    alt = eins("SELECT zeit FROM notizen WHERE benutzer_id=? AND stimme_id=? AND seite=?", current_user.id, sid, seite)
    if alt and alt["zeit"] > zeit:
        return jsonify({"ok": True, "veraltet": True})
    if striche:
        db().execute("INSERT OR REPLACE INTO notizen(benutzer_id, stimme_id, seite, striche, zeit) VALUES(?,?,?,?,?)",
                     (current_user.id, sid, seite, text, zeit))
    else:
        db().execute("DELETE FROM notizen WHERE benutzer_id=? AND stimme_id=? AND seite=?", (current_user.id, sid, seite))
    db().commit()
    return jsonify({"ok": True})


@app.route("/offline")
@login_required
def offline():
    return redirect(url_for("meine_noten"))     # früher eigene Offline-Seite; jetzt eine Ansicht für beides


@app.route("/sw.js")
def service_worker():
    antwort = send_file(os.path.join(BASIS, "static", "sw.js"), mimetype="text/javascript", max_age=0)
    antwort.headers["Cache-Control"] = "no-cache"
    return antwort


@app.route("/manifest.webmanifest")
def manifest():
    return send_file(os.path.join(BASIS, "static", "manifest.webmanifest"),
                     mimetype="application/manifest+json", max_age=3600)


@app.route("/meine-noten/wahl", methods=["POST"])
@login_required
def stimme_waehlen():
    """Musikant wählt für ein Stück eine seiner möglichen Stimmen; die Wahl wird gespeichert."""
    stid = request.form.get("stueck_id", type=int)
    sid = request.form.get("stimme_id", type=int)
    a = auftritt_stand()
    im_auftritt = bool(a and a["stueck_id"] == stid)
    if not im_auftritt and not eins("""SELECT 1 FROM mappe_freigaben f JOIN mappe_stuecke ms ON ms.mappe_id=f.mappe_id
                   WHERE f.benutzer_id=? AND ms.stueck_id=?""", current_user.id, stid):
        abort(403)
    kandidaten, _ = musikant_auswahl(current_user.id, stid)
    gewaehlt = next((k for k in kandidaten if k["id"] == sid), None)
    if not gewaehlt:
        abort(403)
    db().execute("""INSERT OR REPLACE INTO stimmen_wahl(benutzer_id, stueck_id, stimme_id, stimme_name, gewaehlt)
                    VALUES(?,?,?,?,CURRENT_TIMESTAMP)""", (current_user.id, stid, sid, gewaehlt["stimme"]))
    db().commit()
    lage_vergessen()
    if request.form.get("zurueck") == "auftritt":
        return redirect(url_for("auftritt"))
    if request.form.get("zurueck") == "json":
        return jsonify({"ok": True})
    return redirect(url_for("meine_noten") + f"#st{stid}")


# --------------------------------------------------------------------------- Funktionen (Admin)

@app.route("/funktionen", methods=["GET", "POST"])
@admin_noetig
def funktionen():
    """Admin schaltet Funktionen für die ganze Kapelle ein oder aus."""
    if request.method == "POST":
        einstellung_setzen(**{f"funktion_{k}": "1" if request.form.get(k) else "0" for k in FUNKTIONEN})
        db().commit()
        if not funktion("live"):       # ausgeschaltet: einen laufenden Auftritt beenden
            db().execute("UPDATE auftritt SET aktiv=0, version=version+1 WHERE id=1")
            db().execute("DELETE FROM auftritt_vertretung")
            db().commit()
        flash("Gespeichert.", "ok")
        return redirect(url_for("funktionen"))
    return render_template("funktionen.html")


# --------------------------------------------------------------------------- Termine

TERMIN_ROLLEN = ("musikant", "obmann", "kapellmeister")     # werden bei Terminen gefragt
TERMIN_ARTEN = {"probe": "Probe", "auftritt": "Auftritt", "sonstiges": "Sonstiges"}
WOCHENTAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def jetzt_text():
    return datetime.now().strftime("%Y-%m-%dT%H:%M")


def termin_anzeige(t):
    """Termin für die Vorlagen: Datum und Uhrzeit lesbar, vorbei ja/nein."""
    try:
        b = datetime.strptime(t["beginn"], "%Y-%m-%dT%H:%M")
    except (TypeError, ValueError):
        b = None
    d = dict(t)
    d["art_text"] = TERMIN_ARTEN.get(t["art"], t["art"])
    d["datum_text"] = f"{WOCHENTAGE[b.weekday()]}, {b:%d.%m.%Y}" if b else t["beginn"]
    d["zeit_text"] = (f"{b:%H:%M}" + (f"–{t['ende']}" if t["ende"] else "")) if b else ""
    d["vorbei"] = t["beginn"] < jetzt_text()[:10] + "T00:00" if t["beginn"] else False
    d["begonnen"] = t["beginn"] <= jetzt_text()
    d["datum"], d["von"] = (t["beginn"].split("T") + [""])[:2]
    return d


def termin_formular():
    """Eingaben aus dem Termin-Formular prüfen. Gibt (werte, fehler) zurück."""
    f = request.form
    titel = f.get("titel", "").strip()
    art = f.get("art") if f.get("art") in TERMIN_ARTEN else "probe"
    datum, von, bis = f.get("datum", "").strip(), f.get("von", "").strip(), f.get("bis", "").strip()
    try:
        datetime.strptime(f"{datum}T{von or '00:00'}", "%Y-%m-%dT%H:%M")
        if bis:
            datetime.strptime(bis, "%H:%M")
    except ValueError:
        return None, "Bitte Datum und Uhrzeit angeben."
    if not titel:
        titel = TERMIN_ARTEN[art]
    return {"titel": titel[:120], "art": art, "beginn": f"{datum}T{von or '00:00'}", "ende": bis,
            "ort": f.get("ort", "").strip()[:120], "beschreibung": f.get("beschreibung", "").strip()[:2000]}, None


def termin_teilnehmer():
    """Wer bei Terminen gefragt wird: alle aktiven Musikanten, Obmänner und Kapellmeister."""
    return alle(f"""SELECT id, name, benutzername, rolle FROM benutzer
                   WHERE aktiv=1 AND rolle IN ({",".join("?" * len(TERMIN_ROLLEN))})""", *TERMIN_ROLLEN)


def termin_register(tid):
    """Zu- und Absagen nach Registern geordnet (Dirigent zuerst, dann Partiturordnung)."""
    antworten = {a["benutzer_id"]: a for a in alle("SELECT * FROM termin_antworten WHERE termin_id=?", tid)}
    leute = {b["id"]: b for b in termin_teilnehmer()}
    for uid in antworten:                  # auch wer geantwortet hat, aber sonst nicht gefragt wird (z.B. Admin)
        if uid not in leute:
            b = eins("SELECT id, name, benutzername, rolle FROM benutzer WHERE id=?", uid)
            if b:
                leute[uid] = b
    reihenfolge = ["Dirigent"] + instrument_liste() + ["Ohne Register"]
    gruppen = {}
    for uid, b in leute.items():
        inst = benutzer_instrumente(uid)
        reg = "Dirigent" if b["rolle"] == "kapellmeister" else (inst[0] if inst else "Ohne Register")
        a = antworten.get(uid)
        eintrag = {"id": uid, "name": b["name"] or b["benutzername"], "weitere": inst[1:],
                   "bemerkung": a["bemerkung"] if a else "", "ich": uid == current_user.id}
        gr = gruppen.setdefault(reg, {"name": reg, "ja": [], "nein": [], "offen": []})
        gr["ja" if a and a["status"] == "ja" else "nein" if a else "offen"].append(eintrag)
    for gr in gruppen.values():
        for k in ("ja", "nein", "offen"):
            gr[k].sort(key=lambda e: e["name"].casefold())
    return sorted(gruppen.values(), key=lambda gr: reihenfolge.index(gr["name"]) if gr["name"] in reihenfolge
                  else len(reihenfolge))


def termin_zahlen(tid):
    z = {r["status"]: r["n"] for r in alle("SELECT status, COUNT(*) n FROM termin_antworten WHERE termin_id=? GROUP BY status", tid)}
    gefragt = {b["id"] for b in termin_teilnehmer()}
    beantwortet = {r["benutzer_id"] for r in alle("SELECT benutzer_id FROM termin_antworten WHERE termin_id=?", tid)}
    return {"ja": z.get("ja", 0), "nein": z.get("nein", 0), "offen": len(gefragt - beantwortet)}


def termin_liste(where, params, reihenfolge, limit=200):
    meine = {a["termin_id"]: a for a in alle("SELECT * FROM termin_antworten WHERE benutzer_id=?", current_user.id)}
    liste = []
    for t in alle(f"SELECT * FROM termine WHERE {where} ORDER BY beginn {reihenfolge} LIMIT {int(limit)}", *params):
        d = termin_anzeige(t)
        d["meine"] = meine.get(t["id"])
        d["zahlen"] = termin_zahlen(t["id"])
        liste.append(d)
    return liste


@app.route("/termine", methods=["GET", "POST"])
@login_required
@funktion_noetig("termine")
def termine():
    if request.method == "POST":           # neuen Termin anlegen
        if not current_user.darf_termine:
            abort(403)
        werte, fehler = termin_formular()
        if fehler:
            flash(fehler, "fehler")
            return redirect(url_for("termine"))
        db().execute("""INSERT INTO termine(titel, art, beginn, ende, ort, beschreibung, erstellt_von)
                        VALUES(:titel, :art, :beginn, :ende, :ort, :beschreibung, :von)""", {**werte, "von": current_user.id})
        db().commit()
        flash(f"Termin „{werte['titel']}“ angelegt.", "ok")
        return redirect(url_for("termine"))
    heute = jetzt_text()[:10] + "T00:00"
    return render_template("termine.html", kommende=termin_liste("beginn >= ?", (heute,), "ASC"),
                           vergangene=termin_liste("beginn < ?", (heute,), "DESC", 20), arten=TERMIN_ARTEN)


@app.route("/termine/<int:tid>", methods=["GET", "POST"])
@login_required
@funktion_noetig("termine")
def termin(tid):
    t = eins("SELECT * FROM termine WHERE id=?", tid) or abort(404)
    if request.method == "POST":           # Termin ändern oder löschen
        if not current_user.darf_termine:
            abort(403)
        if request.form.get("aktion") == "loeschen":
            db().execute("DELETE FROM termine WHERE id=?", (tid,))
            db().commit()
            flash(f"Termin „{t['titel']}“ gelöscht.", "ok")
            return redirect(url_for("termine"))
        werte, fehler = termin_formular()
        if fehler:
            flash(fehler, "fehler")
        else:
            db().execute("""UPDATE termine SET titel=:titel, art=:art, beginn=:beginn, ende=:ende, ort=:ort,
                            beschreibung=:beschreibung WHERE id=:id""", {**werte, "id": tid})
            db().commit()
            flash("Termin gespeichert.", "ok")
        return redirect(url_for("termin", tid=tid))
    meine = eins("SELECT * FROM termin_antworten WHERE termin_id=? AND benutzer_id=?", tid, current_user.id)
    return render_template("termin.html", t=termin_anzeige(t), register=termin_register(tid), zahlen=termin_zahlen(tid),
                           meine=meine, arten=TERMIN_ARTEN)


@app.route("/termine/<int:tid>/antwort", methods=["POST"])
@login_required
@funktion_noetig("termine")
def termin_antwort(tid):
    """Für einen Termin an- oder abmelden (leer = Antwort zurücknehmen). Nach Beginn nicht mehr änderbar."""
    t = eins("SELECT * FROM termine WHERE id=?", tid) or abort(404)
    if termin_anzeige(t)["begonnen"]:
        flash("Der Termin hat schon begonnen – die Antwort lässt sich nicht mehr ändern.", "fehler")
    else:
        status = request.form.get("status")
        bemerkung = request.form.get("bemerkung", "").strip()[:200]
        if status in ("ja", "nein"):
            db().execute("""INSERT INTO termin_antworten(termin_id, benutzer_id, status, bemerkung, zeit)
                            VALUES(?,?,?,?,CURRENT_TIMESTAMP)
                            ON CONFLICT(termin_id, benutzer_id) DO UPDATE SET status=excluded.status,
                              bemerkung=excluded.bemerkung, zeit=excluded.zeit""", (tid, current_user.id, status, bemerkung))
        else:
            db().execute("DELETE FROM termin_antworten WHERE termin_id=? AND benutzer_id=?", (tid, current_user.id))
        db().commit()
    ziel = request.form.get("zurueck")
    return redirect(url_for("termin", tid=tid) if ziel == "termin" else url_for("termine") + f"#t{tid}")


# --------------------------------------------------------------------------- Auftritt

@app.route("/auftritt", methods=["GET", "POST"])
@login_required
@funktion_noetig("live")
def auftritt():
    """Kapellmeister wählt das Stück – bei allen Musikanten öffnet sich ihre Stimme dazu."""
    if request.method == "POST":
        if not current_user.sieht_alle_stimmen:
            abort(403)
        aktion = request.form.get("aktion")
        a = eins("SELECT * FROM auftritt WHERE id=1")
        mid = request.form.get("mappe_id", type=int) or a["mappe_id"]
        stid = request.form.get("stueck_id", type=int)
        if aktion == "beenden":
            db().execute("UPDATE auftritt SET aktiv=0, version=version+1, geaendert=CURRENT_TIMESTAMP WHERE id=1")
            db().execute("DELETE FROM auftritt_vertretung")      # Vertretungen gelten nur für diesen Auftritt
        else:
            liste = [st["id"] for st in mappe_stuecke(mid)] if mid else []
            if aktion in ("weiter", "zurueck") and a["stueck_id"] in liste:
                i = liste.index(a["stueck_id"]) + (1 if aktion == "weiter" else -1)
                stid = liste[i] if 0 <= i < len(liste) else None
            if stid and (stid in liste or eins("SELECT 1 FROM stuecke WHERE id=? AND geloescht IS NULL", stid)):
                db().execute("""UPDATE auftritt SET aktiv=1, mappe_id=?, stueck_id=?, version=version+1,
                                geaendert=CURRENT_TIMESTAMP WHERE id=1""", (mid, stid))
        db().commit()
        return redirect(url_for("auftritt", mappe=mid) if mid else url_for("auftritt"))

    if current_user.sieht_alle_stimmen:
        a = auftritt_stand()
        alle_mappen = alle("SELECT * FROM mappen ORDER BY name COLLATE NOCASE")
        mid = request.args.get("mappe", type=int) or (a["mappe_id"] if a else None) or \
            (alle_mappen[0]["id"] if alle_mappen else None)
        daten = auftritt_daten(mid)
        return render_template("auftritt_steuerung.html", a=a, mappen=alle_mappen, mid=mid,
                               stuecke=mappe_stuecke(mid) if mid else [], daten=daten)
    if current_user.spielt:
        anwesend_melden(current_user.id)
    return render_template("auftritt.html", daten=auftritt_daten())


# ---- Wer ist da? Jede geöffnete Seite eines Musikanten fragt alle paar Sekunden den Auftritt ab;
# wer sich in der letzten Minute gemeldet hat, gilt als anwesend.
ANWESEND = {}
ANWESEND_SEKUNDEN = 60
LAGE_CACHE = {}
LAGE_SPERRE = threading.Lock()


def anwesend_melden(uid):
    neu = not ist_anwesend(uid)
    ANWESEND[uid] = time.time()
    if neu:                       # jemand ist (wieder) da: Besetzung neu berechnen
        lage_vergessen()


def ist_anwesend(uid):
    return time.time() - ANWESEND.get(uid, 0) < ANWESEND_SEKUNDEN


def auftritt_vertretung_von(uid, mappe_id):
    """Für wen spielt uid in diesem Auftritt? (nur Register-Kollegen derselben Mappe)"""
    r = eins("SELECT fuer_id FROM auftritt_vertretung WHERE benutzer_id=?", uid)
    if not r or not mappe_id:
        return None
    return next((k for k in register_kollegen(uid, mappe_id) if k["id"] == r["fuer_id"]), None)


def auftritt_stimme(uid, stueck_id, mappe_id, tags=None):
    """(kandidaten, gewählt, vertretung) eines Musikanten im Auftritt – in der Vertretung die Stimme des Kollegen."""
    tags = tags if tags is not None else benutzer_instrumente(uid)
    kandidaten, gew = musikant_auswahl(uid, stueck_id, tags, mappe_id)
    fuer = auftritt_vertretung_von(uid, mappe_id)
    if fuer:
        _, seine = musikant_auswahl(fuer["id"], stueck_id, benutzer_instrumente(fuer["id"]), mappe_id)
        treffer = next((k for k in kandidaten if seine and k["id"] == seine["id"]), None)
        if treffer:
            gew = treffer
    return kandidaten, gew, fuer


def besetzung_lage(mappe_id, stueck_id):
    """Wer ist da, und bleibt dadurch eine Stimme unbesetzt? Beispiel: Gabriel (2. Posaune) fehlt, Martin und
    Maximilian spielen beide die 1. – dann ist die 2. Posaune eine Lücke, und Martin/Maximilian könnten sie übernehmen."""
    schluessel = (mappe_id, stueck_id)
    with LAGE_SPERRE:
        alt = LAGE_CACHE.get(schluessel)
        if alt and time.time() - alt[0] < 4:
            return alt[1]
    leute = mappe_musikanten(mappe_id, nur_mit_anmeldung=True)
    soll, ist, info = {}, {}, {}
    for b in leute:
        tags = benutzer_instrumente(b["id"])
        name = b["name"] or b["benutzername"]
        _, eigen = musikant_auswahl(b["id"], stueck_id, tags, mappe_id)
        da = ist_anwesend(b["id"])
        info[b["id"]] = {"id": b["id"], "name": name, "da": da, "tags": tags, "stimme": None}
        if eigen:
            soll.setdefault(eigen["id"], {"stimme": eigen["stimme"], "leute": []})["leute"].append(info[b["id"]])
        if da:
            _, gew, fuer = auftritt_stimme(b["id"], stueck_id, mappe_id, tags)
            if gew:
                info[b["id"]].update(stimme=gew["stimme"], fuer=fuer["name"] if fuer else None)
                ist.setdefault(gew["id"], {"stimme": gew["stimme"], "leute": []})["leute"].append(info[b["id"]])
    luecken = []
    for sid, s in soll.items():
        if sid in ist:
            continue
        helfer = [p for i in ist.values() if len(i["leute"]) > 1 for p in i["leute"]
                  if familie(s["stimme"]) in p["tags"] and not p.get("fuer")]
        luecken.append({"stimme_id": sid, "stimme": s["stimme"],
                        "fehlt": [{"id": p["id"], "name": p["name"]} for p in s["leute"]],
                        "helfer": [{"id": p["id"], "name": p["name"], "stimme": p["stimme"]} for p in helfer]})
    lage = {"anwesend": sorted((p for p in info.values() if p["da"]), key=lambda p: alphabetisch(p["name"])),
            "fehlen": sorted((p for p in info.values() if not p["da"]), key=lambda p: alphabetisch(p["name"])),
            "luecken": sorted(luecken, key=lambda l: stimme_schluessel(l["stimme"]))}
    for p in info.values():
        p.pop("tags", None)
    with LAGE_SPERRE:
        LAGE_CACHE[schluessel] = (time.time(), lage)
    return lage


def lage_vergessen():
    with LAGE_SPERRE:
        LAGE_CACHE.clear()


def auftritt_daten(mappe_id=None):
    """Alles, was die Auftritt-Seite zum Anzeigen braucht – für Musikanten ihre Stimme (oder die des Kollegen,
    den sie vertreten) samt eigener Notizen, für Kapellmeister/Archivar die Partitur und die Anwesenheit."""
    a = auftritt_stand()
    d = {"aktiv": bool(a), "version": eins("SELECT version FROM auftritt WHERE id=1")["version"],
         "stueck_id": None, "titel": None, "pdf": None, "gewaehlt": None, "kandidaten": [],
         "steuern": current_user.sieht_alle_stimmen, "notizen": {}, "fremde_notizen": {},
         "vertretung": None, "kollegen": [], "vorschlag": None, "lage": None}
    if not a:
        if current_user.sieht_alle_stimmen and mappe_id:
            d["lage"] = besetzung_lage(mappe_id, None)
        return d
    d.update(stueck_id=a["stueck_id"], titel=a["titel"])
    frei = False
    if current_user.sieht_alle_stimmen:
        kandidaten = sortiert(alle("SELECT * FROM stimmen WHERE stueck_id=?", a["stueck_id"]))
        gewaehlt = next((k for k in kandidaten if ist_partitur(k["stimme"])), kandidaten[0] if kandidaten else None)
        if a["mappe_id"]:
            d["lage"] = besetzung_lage(a["mappe_id"], a["stueck_id"])
    else:
        frei = bool(a["mappe_id"] and eins("SELECT 1 FROM mappe_freigaben WHERE mappe_id=? AND benutzer_id=?",
                                           a["mappe_id"], current_user.id))
        kandidaten, gewaehlt, fuer = auftritt_stimme(current_user.id, a["stueck_id"], a["mappe_id"] if frei else None)
        if frei:
            d["kollegen"] = [{"id": k["id"], "name": k["name"], "stimme": k["stimme"]}
                             for k in register_kollegen(current_user.id, a["mappe_id"])]
            d["vertretung"] = {"id": fuer["id"], "name": fuer["name"]} if fuer else None
            if not fuer:       # fehlt jemand, dessen Stimme niemand spielt, und ich spiele doppelt? -> Vorschlag
                for l in besetzung_lage(a["mappe_id"], a["stueck_id"])["luecken"]:
                    if any(h["id"] == current_user.id for h in l["helfer"]):
                        kollege = next((f for f in l["fehlt"] if f["id"] in {k["id"] for k in d["kollegen"]}), None)
                        if kollege:
                            d["vorschlag"] = {"fuer": kollege["id"], "name": kollege["name"], "stimme": l["stimme"]}
                            break
        if gewaehlt and funktion("notizen"):
            d["notizen"] = notizen_laden(current_user.id, {gewaehlt["id"]}).get(str(gewaehlt["id"]), {})
            if fuer:
                d["fremde_notizen"] = notizen_laden(fuer["id"], {gewaehlt["id"]}).get(str(gewaehlt["id"]), {})
    wer = {}
    if not current_user.sieht_alle_stimmen and frei:
        wer = wer_spielt(register_kollegen(current_user.id, a["mappe_id"]), a["mappe_id"], [a["stueck_id"]])
    d["kandidaten"] = []
    for k in kandidaten:
        namen = wer.get((a["stueck_id"], k["id"]), [])
        d["kandidaten"].append({"id": k["id"], "pdf": url_for("stimme_pdf", sid=k["id"]),
                                "stimme": (k["stimme"] or "?") + (f" ({', '.join(namen)})" if namen else "")})
    if gewaehlt:
        d.update(gewaehlt=gewaehlt["id"], pdf=url_for("stimme_pdf", sid=gewaehlt["id"]))
    return d


@app.route("/auftritt/vertretung", methods=["POST"])
@login_required
@funktion_noetig("live")
def auftritt_vertreten():
    """Musikant spielt in diesem Auftritt für einen fehlenden Kollegen aus seinem Register (leer = für sich selbst)."""
    a = auftritt_stand()
    fuer = request.form.get("fuer", type=int)
    if fuer:
        if not a or not a["mappe_id"] or not any(k["id"] == fuer for k in register_kollegen(current_user.id, a["mappe_id"])):
            abort(403)
        db().execute("INSERT OR REPLACE INTO auftritt_vertretung(benutzer_id, fuer_id) VALUES(?,?)", (current_user.id, fuer))
    else:
        db().execute("DELETE FROM auftritt_vertretung WHERE benutzer_id=?", (current_user.id,))
    db().commit()
    lage_vergessen()
    return jsonify(auftritt_daten())


@app.route("/auftritt/stand")
@login_required
def auftritt_status():
    if not funktion("live"):
        return jsonify({"aktiv": False, "version": -1})
    if current_user.spielt:
        anwesend_melden(current_user.id)
    return jsonify(auftritt_daten(request.args.get("mappe", type=int)))


@app.errorhandler(403)
def _verboten(_e):
    return render_template("fehler.html", text="Dafür hast du keine Berechtigung."), 403


@app.errorhandler(404)
def _nicht_gefunden(_e):
    return render_template("fehler.html", text="Seite nicht gefunden."), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"Notenarchiv läuft auf http://localhost:{port}")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=port, debug=False)
