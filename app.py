"""Notenarchiv – digitale Notenverwaltung für Musikkapellen.

Rollen:
  admin     – legt Benutzer an, vergibt Rollen; hat zusätzlich alle Archivar-Rechte
  archivar  – liest Noten ein (PDF), bearbeitet Daten, verwaltet Mappen und Freigaben
  musikant  – sieht nur seine eigenen Stimmen in den für ihn freigegebenen Mappen
"""
import csv
import io
import os
import re
import secrets
import sqlite3
import uuid
import zipfile
from functools import wraps

from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, send_file, session, url_for)
from flask_login import (LoginManager, UserMixin, current_user, login_required,
                         login_user, logout_user)
from werkzeug.security import check_password_hash, generate_password_hash

from pypdf import PdfReader, PdfWriter

from pdf_header import (FAMILIEN_NAMEN, analysiere_sammel_pdf, instrument_familie,
                        normalisiere_stimme, stimme_schluessel, stimmen_sortierschluessel,
                        titel_schluessel)

BASIS = os.path.dirname(os.path.abspath(__file__))
DATEN = os.environ.get("NOTENARCHIV_DATEN", os.path.join(BASIS, "daten"))
PDF_ORDNER = os.path.join(DATEN, "pdfs")
DB_PFAD = os.path.join(DATEN, "noten.db")
os.makedirs(PDF_ORDNER, exist_ok=True)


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

ROLLEN = {"admin": "Administrator", "archivar": "Archivar", "musikant": "Musikant"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS benutzer(
  id INTEGER PRIMARY KEY,
  benutzername TEXT UNIQUE NOT NULL COLLATE NOCASE,
  name TEXT,
  passwort TEXT NOT NULL,
  rolle TEXT NOT NULL CHECK(rolle IN ('admin','archivar','musikant')),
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
CREATE TABLE IF NOT EXISTS mappe_freigaben(
  mappe_id INTEGER NOT NULL REFERENCES mappen(id) ON DELETE CASCADE,
  benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
  PRIMARY KEY(mappe_id, benutzer_id));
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
    # Erweiterungen älterer Datenbanken: Herkunft aus Sammel-PDFs
    spalten = {r[1] for r in con.execute("PRAGMA table_info(stimmen)")}
    if "quelldatei" not in spalten:
        con.execute("ALTER TABLE stimmen ADD COLUMN quelldatei TEXT")   # ungeteilte Original-PDF
    if "seiten" not in spalten:
        con.execute("ALTER TABLE stimmen ADD COLUMN seiten TEXT")       # z.B. "3-4"
    if "stimme" not in {r[1] for r in con.execute("PRAGMA table_info(mappe_freigaben)")}:
        con.execute("ALTER TABLE mappe_freigaben ADD COLUMN stimme TEXT")   # z.B. "1. Posaune"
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

    @property
    def ist_admin(self):
        return self.rolle == "admin"

    @property
    def ist_archivar(self):
        return self.rolle in ("admin", "archivar")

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


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals.update(csrf_token=csrf_token, ROLLEN=ROLLEN)


@app.context_processor
def _kontext():
    offen = 0
    if current_user.is_authenticated and current_user.ist_archivar:
        offen = eins("SELECT COUNT(*) n FROM stimmen WHERE geprueft=0")["n"]
    return {"offen_zu_pruefen": offen}


@app.before_request
def _vorab():
    if request.endpoint in ("static",):
        return
    if request.method == "POST":
        token = request.form.get("csrf", "")
        if not token or not secrets.compare_digest(token, session.get("csrf", "")):
            abort(400, "Ungültiges Formular – bitte Seite neu laden.")
    if request.endpoint != "einrichten" and eins("SELECT COUNT(*) n FROM benutzer")["n"] == 0:
        return redirect(url_for("einrichten"))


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
            db().execute("UPDATE benutzer SET passwort=? WHERE id=?", (generate_password_hash(neu), current_user.id))
            db().commit()
            flash("Passwort geändert.", "ok")
            return redirect(url_for("start"))
    return render_template("passwort.html")


@app.route("/")
@login_required
def start():
    if current_user.ist_archivar:
        return redirect(url_for("archiv"))
    return redirect(url_for("meine_noten"))


# --------------------------------------------------------------------------- Hilfsfunktionen

def stueck_finden_oder_anlegen(titel, komponist="", arrangeur=""):
    row = eins("SELECT * FROM stuecke WHERE tkey(titel)=?", titel_schluessel(titel))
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
        vorhanden = eins("SELECT id FROM stuecke WHERE tkey(titel)=? AND id<>?", titel_schluessel(titel), alt)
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


def bekannte_stimmen():
    namen = {r["stimme"] for r in alle("SELECT DISTINCT stimme FROM stimmen WHERE stimme<>''")}
    return sorted(namen, key=stimmen_sortierschluessel)


def sortiert(stimmen):
    """Stimmen in fester Partiturordnung: Flöte, Klarinette, Saxophon, … und darin 1., 2., 3."""
    return sorted(stimmen, key=lambda r: stimmen_sortierschluessel(r["stimme"]))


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
    return sorted((v[0] for v in zaehler.values() if len(v) > 1), key=stimmen_sortierschluessel)


def benutzer_instrumente(uid):
    tags = [r["instrument"] for r in alle("SELECT instrument FROM benutzer_instrumente WHERE benutzer_id=?", uid)]
    return sorted(tags, key=lambda t: FAMILIEN_NAMEN.index(t) if t in FAMILIEN_NAMEN else len(FAMILIEN_NAMEN))


def _nummer(stimme):
    m = re.match(r"\s*(\d+)", stimme or "")
    return int(m.group(1)) if m else 0


def passt_zu(stimme, vorgabe):
    """Passt eine konkrete Stimme ("1. Posaune in C") zur Vorgabe ("1. Posaune")?"""
    return (instrument_familie(stimme) == instrument_familie(vorgabe)
            and _nummer(stimme) == _nummer(vorgabe))


def vorgabe_fuer(uid, stueck_id):
    """Vom Archivar in einer freigegebenen Mappe zugewiesene Stimme (neueste Mappe zuerst)."""
    r = eins("""SELECT f.stimme FROM mappe_freigaben f JOIN mappe_stuecke ms ON ms.mappe_id=f.mappe_id
                WHERE f.benutzer_id=? AND ms.stueck_id=? AND COALESCE(f.stimme,'')<>''
                ORDER BY f.mappe_id DESC LIMIT 1""", uid, stueck_id)
    return r["stimme"] if r else None


def vorgabe_optionen(tags, mappe_id):
    """Mögliche Zuweisungen für einen Musikanten: Instrument + Nummer, z.B. "1. Posaune", "2. Tenorhorn"."""
    vorhanden = {(instrument_familie(r["stimme"]), _nummer(r["stimme"])) for r in alle(
        """SELECT s.stimme FROM stimmen s JOIN mappe_stuecke ms ON ms.stueck_id=s.stueck_id
           WHERE ms.mappe_id=? AND s.stimme<>''""", mappe_id)}
    optionen = []
    for t in tags:
        nummern = {n for f, n in vorhanden if f == t} | {1, 2, 3}
        optionen += [f"{n}. {t}" if n else t for n in sorted(nummern)]
    return optionen


def musikant_auswahl(uid, stueck_id, instrumente=None):
    """(kandidaten, gewaehlt): alle Stimmen des Stücks zu den Instrument-Tags des Musikanten
    und die Stimme, die ihm angezeigt wird – seine gespeicherte Wahl für dieses Stück,
    sonst dieselbe Stimme wie bei seiner letzten Wahl (z.B. wieder "2. Posaune in C")."""
    tags = set(instrumente if instrumente is not None else benutzer_instrumente(uid))
    kandidaten = sortiert([r for r in alle("SELECT * FROM stimmen WHERE stueck_id=?", stueck_id)
                           if r["stimme"] and instrument_familie(r["stimme"]) in tags])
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
    vorgabe = vorgabe_fuer(uid, stueck_id)
    if vorgabe:
        treffer = [k for k in kandidaten if passt_zu(k["stimme"], vorgabe)] or \
                  [k for k in kandidaten if instrument_familie(k["stimme"]) == instrument_familie(vorgabe)]
        if treffer:
            return kandidaten, treffer[0]
    letzte = eins("SELECT stimme_name FROM stimmen_wahl WHERE benutzer_id=? ORDER BY gewaehlt DESC, rowid DESC LIMIT 1", uid)
    if letzte and letzte["stimme_name"]:
        for k in kandidaten:
            if stimme_schluessel(k["stimme"]) == stimme_schluessel(letzte["stimme_name"]):
                return kandidaten, k
        familie, nr = instrument_familie(letzte["stimme_name"]), _nummer(letzte["stimme_name"])
        for k in kandidaten:
            if instrument_familie(k["stimme"]) == familie and _nummer(k["stimme"]) == nr:
                return kandidaten, k
    return kandidaten, kandidaten[0]


def mappe_stuecke(mappe_id):
    return alle("""SELECT st.*, ms.position FROM mappe_stuecke ms JOIN stuecke st ON st.id=ms.stueck_id
                   WHERE ms.mappe_id=? ORDER BY ms.position, st.titel""", mappe_id)


def musikant_stimmen_in_mappe(benutzer, mappe_id):
    """[(stueck, kandidaten, gewaehlt)] in der Reihenfolge der Mappe."""
    tags = benutzer.instrumente()
    return [(st, *musikant_auswahl(benutzer.id, st["id"], tags)) for st in mappe_stuecke(mappe_id)]


def musikant_darf(stimme_row):
    if instrument_familie(stimme_row["stimme"]) not in set(current_user.instrumente()):
        return False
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
    sql = "SELECT st.*, (SELECT COUNT(*) FROM stimmen s WHERE s.stueck_id=st.id) anzahl FROM stuecke st"
    args = []
    if q:
        like = f"%{q}%"
        sql += """ WHERE st.titel LIKE ? OR st.komponist LIKE ? OR st.arrangeur LIKE ?
                   OR st.id IN (SELECT stueck_id FROM stimmen WHERE stimme LIKE ?)"""
        args = [like] * 4
    stuecke = alle(sql + " ORDER BY st.titel COLLATE NOCASE", *args)
    stimmen = stimmen_je_stueck("SELECT * FROM stimmen")
    return render_template("archiv.html", stuecke=stuecke, stimmen=stimmen, q=q,
                           gesamt=eins("SELECT COUNT(*) n FROM stimmen")["n"])


@app.route("/einlesen", methods=["GET", "POST"])
@archivar_noetig
def einlesen():
    if request.method == "POST":
        anzahl, fehler, aufgeteilt, betroffen = 0, [], [], set()
        for f in request.files.getlist("pdfs"):
            if not f or not f.filename:
                continue
            if not f.filename.lower().endswith(".pdf"):
                fehler.append(f"{f.filename}: keine PDF-Datei")
                continue
            name = uuid.uuid4().hex + ".pdf"
            pfad = os.path.join(PDF_ORDNER, name)
            f.save(pfad)
            with open(pfad, "rb") as fh:
                if fh.read(5) != b"%PDF-":
                    os.remove(pfad)
                    fehler.append(f"{f.filename}: Datei ist keine gültige PDF")
                    continue
            info, teile = analysiere_sammel_pdf(pfad, f.filename)
            titel = info["titel"] or os.path.splitext(f.filename)[0]
            sid = stueck_finden_oder_anlegen(titel, info["komponist"], info["arrangeur"])
            betroffen.add(sid)
            if len(teile) > 1:
                # Sammel-PDF (ganzer Stimmensatz): in einzelne Stimmen auftrennen,
                # alle Stimmen bekommen Titel, Komponist und Arrangeur des Stücks.
                for t in teile:
                    db().execute("""INSERT INTO stimmen(stueck_id, stimme, datei, originalname, rohtext, quelle,
                                    geprueft, quelldatei, seiten) VALUES(?,?,?,?,?,?,0,?,?)""",
                                 (sid, t["stimme"], pdf_teil_speichern(name, t["von"], t["bis"]),
                                  f"{f.filename} (S. {t['von']}–{t['bis']})", info["rohtext"], info["quelle"],
                                  name, f"{t['von']}-{t['bis']}"))
                aufgeteilt.append(f"{f.filename}: {len(teile)} Stimmen erkannt")
                anzahl += len(teile)
            else:
                db().execute("""INSERT INTO stimmen(stueck_id, stimme, datei, originalname, rohtext, quelle, geprueft)
                                VALUES(?,?,?,?,?,?,0)""",
                             (sid, info["stimme"], name, f.filename, info["rohtext"], info["quelle"]))
                anzahl += 1
        db().commit()
        if anzahl:
            flash(f"{anzahl} Stimme(n) eingelesen. Bitte die erkannten Daten prüfen.", "ok")
        for a in aufgeteilt:
            flash(f"Aufgetrennt – {a}.", "ok")
        for sid in betroffen:
            doppelt = doppelte_stimmen(sid)
            if doppelt:
                flash(f"Achtung: In „{eins('SELECT titel FROM stuecke WHERE id=?', sid)['titel']}“ gibt es Stimmen doppelt "
                      f"({', '.join(doppelt)}) – beim Prüfen wählst du, welche Fassung bleibt.", "fehler")
        for fe in fehler:
            flash(fe, "fehler")
        return redirect(url_for("pruefen") if anzahl else url_for("einlesen"))
    return render_template("einlesen.html")


@app.route("/pruefen", methods=["GET", "POST"])
@archivar_noetig
def pruefen():
    if request.method == "POST":
        if request.form.get("loeschen"):
            return stimme_loeschen_intern(int(request.form["loeschen"]), url_for("pruefen"))
        n, weg = 0, []
        for sid in request.form.getlist("ids", type=int):
            if not request.form.get(f"ok_{sid}"):
                continue
            wahl = request.form.get(f"doppelt_{sid}", "beide")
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
        dateien = []
        for sid in set(weg):
            row = eins("SELECT * FROM stimmen WHERE id=?", sid)
            if row:
                db().execute("DELETE FROM stimmen WHERE id=?", (sid,))
                dateien += [row["datei"], row["quelldatei"]]
        leere_stuecke_entfernen()
        db().commit()
        dateien_loeschen_falls_unbenutzt(dateien)
        flash(f"{n} Stimme(n) übernommen." + (f" {len(set(weg))} doppelte Fassung(en) gelöscht." if weg else ""), "ok")
        return redirect(url_for("pruefen"))
    eintraege = alle("""SELECT s.*, st.titel, st.komponist, st.arrangeur FROM stimmen s
                        JOIN stuecke st ON st.id=s.stueck_id WHERE s.geprueft=0 ORDER BY s.id""")
    # Gibt es diese Stimme im Stück schon (früher eingelesen)?
    doppelt = {}
    for e in eintraege:
        if e["stimme"]:
            vorhanden = [r for r in alle("SELECT * FROM stimmen WHERE stueck_id=? AND id<?", e["stueck_id"], e["id"])
                         if stimme_schluessel(r["stimme"]) == stimme_schluessel(e["stimme"])]
            if vorhanden:
                doppelt[e["id"]] = vorhanden
    return render_template("pruefen.html", eintraege=eintraege, bekannte=bekannte_stimmen(), doppelt=doppelt)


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
        naechste = eins("SELECT id FROM stimmen WHERE geprueft=0 ORDER BY id")
        if request.form.get("weiter") and naechste:
            return redirect(url_for("stimme_bearbeiten", sid=naechste["id"]))
        neu = eins("SELECT stueck_id FROM stimmen WHERE id=?", sid)
        return redirect(url_for("stueck", stid=neu["stueck_id"]))
    titel = [r["titel"] for r in alle("SELECT titel FROM stuecke ORDER BY titel COLLATE NOCASE")]
    return render_template("stimme.html", s=row, bekannte=bekannte_stimmen(), titel_liste=titel)


def stimme_loeschen_intern(sid, ziel):
    row = eins("SELECT * FROM stimmen WHERE id=?", sid)
    if row:
        db().execute("DELETE FROM stimmen WHERE id=?", (sid,))
        leere_stuecke_entfernen()
        db().commit()
        dateien_loeschen_falls_unbenutzt([row["datei"], row["quelldatei"]])
        flash(f"Stimme „{row['stimme'] or row['originalname']}“ gelöscht.", "ok")
    return redirect(ziel)


@app.route("/stimme/<int:sid>/loeschen", methods=["POST"])
@archivar_noetig
def stimme_loeschen(sid):
    row = eins("SELECT stueck_id FROM stimmen WHERE id=?", sid)
    ziel = url_for("archiv")
    if row and eins("SELECT COUNT(*) n FROM stimmen WHERE stueck_id=?", row["stueck_id"])["n"] > 1:
        ziel = url_for("stueck", stid=row["stueck_id"])
    return stimme_loeschen_intern(sid, ziel)


@app.route("/stimme/<int:sid>/pdf")
@login_required
def stimme_pdf(sid):
    row = eins("SELECT s.*, st.titel FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id WHERE s.id=?", sid)
    if not row:
        abort(404)
    if not current_user.ist_archivar and not musikant_darf(row):
        abort(403)
    name = dateiname_sicher(f"{row['titel']} - {row['stimme'] or 'Stimme'}") + ".pdf"
    return send_file(os.path.join(PDF_ORDNER, row["datei"]), mimetype="application/pdf",
                     as_attachment=bool(request.args.get("download")), download_name=name)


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
        bisher = alle("SELECT * FROM stimmen WHERE quelldatei=? ORDER BY CAST(seiten AS INTEGER)", quelle)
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
        leere_stuecke_entfernen()
        db().commit()
        dateien_loeschen_falls_unbenutzt(alte_dateien)
        flash(f"In {len(teile)} Stimme(n) aufgeteilt.", "ok")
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
        anderes = eins("SELECT * FROM stuecke WHERE tkey(titel)=? AND id<>?", titel_schluessel(titel), stid)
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
@archivar_noetig
def stueck_gesamt_pdf(stid):
    """Alle Stimmen eines Stücks in fester Reihenfolge als eine PDF."""
    st = eins("SELECT * FROM stuecke WHERE id=?", stid)
    if not st:
        abort(404)
    writer = PdfWriter()
    for s in sortiert(alle("SELECT * FROM stimmen WHERE stueck_id=?", stid)):
        writer.append(os.path.join(PDF_ORDNER, s["datei"]), outline_item=s["stimme"] or "Stimme")
    puffer = io.BytesIO()
    writer.write(puffer)
    puffer.seek(0)
    return send_file(puffer, mimetype="application/pdf", as_attachment=bool(request.args.get("download")),
                     download_name=dateiname_sicher(st["titel"]) + " - alle Stimmen.pdf")


@app.route("/stueck/<int:stid>/loeschen", methods=["POST"])
@archivar_noetig
def stueck_loeschen(stid):
    st = eins("SELECT * FROM stuecke WHERE id=?", stid)
    if st:
        rows = alle("SELECT datei, quelldatei FROM stimmen WHERE stueck_id=?", stid)
        db().execute("DELETE FROM stimmen WHERE stueck_id=?", (stid,))
        db().execute("DELETE FROM stuecke WHERE id=?", (stid,))
        db().commit()
        dateien_loeschen_falls_unbenutzt([r["datei"] for r in rows] + [r["quelldatei"] for r in rows])
        flash(f"Stück „{st['titel']}“ mit {len(rows)} Stimme(n) gelöscht.", "ok")
    return redirect(url_for("archiv"))


@app.route("/export.csv")
@archivar_noetig
def export_csv():
    puffer = io.StringIO()
    w = csv.writer(puffer, delimiter=";")
    w.writerow(["Titel", "Komponist", "Arrangeur", "Stimme", "Originaldatei", "Geprüft", "Mappen"])
    for r in alle("""SELECT st.titel, st.komponist, st.arrangeur, s.stimme, s.originalname, s.geprueft,
                     (SELECT GROUP_CONCAT(m.name, ', ') FROM mappen m JOIN mappe_stuecke ms ON ms.mappe_id=m.id
                      WHERE ms.stueck_id=st.id) mappen
                     FROM stimmen s JOIN stuecke st ON st.id=s.stueck_id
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
            db().execute("UPDATE mappen SET name=?, beschreibung=? WHERE id=?",
                         (name, request.form.get("beschreibung", "").strip(), mid))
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
                         ORDER BY titel COLLATE NOCASE""", mid)
    freigegeben = {r["benutzer_id"]: r["stimme"] or "" for r in alle(
        "SELECT benutzer_id, stimme FROM mappe_freigaben WHERE mappe_id=?", mid)}
    musikanten = []
    for b in alle("SELECT * FROM benutzer WHERE rolle='musikant' AND aktiv=1 ORDER BY name, benutzername"):
        tags = benutzer_instrumente(b["id"])
        fehlend = [st["titel"] for st in stuecke
                   if not any(instrument_familie(s["stimme"]) in tags for s in stimmen.get(st["id"], []))]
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
        if current_user.ist_archivar:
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


# --------------------------------------------------------------------------- Musikanten & Benutzer

@app.route("/musikanten", methods=["GET", "POST"])
@archivar_noetig
def musikanten():
    if request.method == "POST":
        uid = request.form.get("benutzer_id", type=int)
        if eins("SELECT 1 FROM benutzer WHERE id=? AND rolle='musikant'", uid):
            tags = [t for t in request.form.getlist("instrumente") if t in FAMILIEN_NAMEN]
            db().execute("DELETE FROM benutzer_instrumente WHERE benutzer_id=?", (uid,))
            for t in tags:
                db().execute("INSERT OR IGNORE INTO benutzer_instrumente(benutzer_id, instrument) VALUES(?,?)", (uid, t))
            db().commit()
            flash("Instrumente gespeichert.", "ok")
        return redirect(url_for("musikanten") + f"#m{uid}")
    liste = [{"b": b, "instrumente": set(benutzer_instrumente(b["id"]))}
             for b in alle("SELECT * FROM benutzer WHERE rolle='musikant' ORDER BY name, benutzername")]
    vorhanden = {instrument_familie(r["stimme"]) for r in alle("SELECT DISTINCT stimme FROM stimmen")}
    return render_template("musikanten.html", liste=liste, familien=FAMILIEN_NAMEN, vorhanden=vorhanden)


@app.route("/benutzer", methods=["GET", "POST"])
@admin_noetig
def benutzer():
    if request.method == "POST":
        bn = request.form.get("benutzername", "").strip()
        pw = request.form.get("passwort", "")
        r = request.form.get("rolle")
        if not bn or len(pw) < 8 or r not in ROLLEN:
            flash("Benutzername, Rolle und Passwort (mind. 8 Zeichen) angeben.", "fehler")
        elif eins("SELECT 1 FROM benutzer WHERE benutzername=?", bn):
            flash("Diesen Benutzernamen gibt es schon.", "fehler")
        else:
            db().execute("INSERT INTO benutzer(benutzername, name, passwort, rolle) VALUES(?,?,?,?)",
                         (bn, request.form.get("name", "").strip(), generate_password_hash(pw), r))
            db().commit()
            flash(f"Benutzer „{bn}“ angelegt." + (" Gib ihm unter „Musikanten“ seine Instrumente."
                                                   if r == "musikant" else ""), "ok")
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
    db().execute("UPDATE benutzer SET name=?, rolle=?, aktiv=? WHERE id=?",
                 (request.form.get("name", "").strip(), r, aktiv, uid))
    pw = request.form.get("passwort", "")
    if pw:
        if len(pw) < 8:
            flash("Passwort nicht geändert: mindestens 8 Zeichen.", "fehler")
        else:
            db().execute("UPDATE benutzer SET passwort=? WHERE id=?", (generate_password_hash(pw), uid))
    db().commit()
    flash(f"Benutzer „{b['benutzername']}“ gespeichert.", "ok")
    return redirect(url_for("benutzer"))


# --------------------------------------------------------------------------- Musikant

@app.route("/meine-noten")
@login_required
def meine_noten():
    liste = []
    for m in alle("""SELECT m.*, f.stimme AS zugewiesen FROM mappen m JOIN mappe_freigaben f ON f.mappe_id=m.id
                     WHERE f.benutzer_id=? ORDER BY m.name COLLATE NOCASE""", current_user.id):
        liste.append((m, musikant_stimmen_in_mappe(current_user, m["id"])))
    return render_template("meine_noten.html", mappen=liste, instrumente=current_user.instrumente())


@app.route("/meine-noten/wahl", methods=["POST"])
@login_required
def stimme_waehlen():
    """Musikant wählt für ein Stück eine seiner möglichen Stimmen; die Wahl wird gespeichert."""
    stid = request.form.get("stueck_id", type=int)
    sid = request.form.get("stimme_id", type=int)
    if not eins("""SELECT 1 FROM mappe_freigaben f JOIN mappe_stuecke ms ON ms.mappe_id=f.mappe_id
                   WHERE f.benutzer_id=? AND ms.stueck_id=?""", current_user.id, stid):
        abort(403)
    kandidaten, _ = musikant_auswahl(current_user.id, stid)
    gewaehlt = next((k for k in kandidaten if k["id"] == sid), None)
    if not gewaehlt:
        abort(403)
    db().execute("""INSERT OR REPLACE INTO stimmen_wahl(benutzer_id, stueck_id, stimme_id, stimme_name, gewaehlt)
                    VALUES(?,?,?,?,CURRENT_TIMESTAMP)""", (current_user.id, stid, sid, gewaehlt["stimme"]))
    db().commit()
    return redirect(url_for("meine_noten") + f"#st{stid}")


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
