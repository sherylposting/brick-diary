"""Diary web app. Run: python src/app.py"""
import calendar
import getpass
import json
import re
import secrets
import tempfile
import threading
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import (Flask, abort, g, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from flask.sessions import SecureCookieSessionInterface
from werkzeug.security import check_password_hash, generate_password_hash

from import_journey import run_import
from marks import PHOTO_TYPES, VIDEO_TYPES, attached_names, photo_ending, summary
from store import Store

DIARY_DB = Path.home() / "brick-diary-data" / "diary.db"  # outside the project and Git
MAX_TRIES, TRY_WINDOW = 5, 300  # 5 wrong passwords per 300 seconds


def parse_day(text):
    """Turn '2026-12-29' into a date, or answer 'page not found'."""
    if not re.fullmatch(r"(19|2\d)\d\d-\d\d-\d\d", text):
        abort(404)
    try:
        return date.fromisoformat(text)
    except ValueError:
        abort(404)


def check_id(entry_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", entry_id):
        abort(404)


def for_list(entries):
    """Prepare entries for timeline.html."""
    return [{"id": e["id"], "is_draft": e["is_draft"],
             "when": datetime.fromisoformat(e["written_at"]), **summary(e["title"], e["text"])}
            for e in entries]


class LoginCookie(SecureCookieSessionInterface):
    """Over Tailscale (https) the cookie is marked Secure: never sent unencrypted."""

    def get_cookie_secure(self, app):
        return request.headers.get("X-Forwarded-Proto") == "https"


def create_app(db_path):
    app = Flask(__name__)
    app.session_interface = LoginCookie()
    store = Store(str(db_path))
    photos = Path(db_path).resolve().parent / "photos"  # next to the database
    photos.mkdir(exist_ok=True)
    upload = photos.parent / "journey-upload.zip"  # only exists between preview and import
    upload.unlink(missing_ok=True)
    if not store.get_setting("secret_key"):
        store.set_setting("secret_key", secrets.token_hex(32))
    app.config.update(
        SECRET_KEY=store.get_setting("secret_key"),  # signs the login cookie
        SESSION_COOKIE_NAME="diary",
        SESSION_COOKIE_HTTPONLY=True,  # page scripts cannot read the cookie
        SESSION_COOKIE_SAMESITE="Strict",  # other sites cannot make use of it
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),  # counted from last use
        # Addresses the app answers to. Tailscale gives this PC a name ending in .ts.net.
        TRUSTED_HOSTS=["127.0.0.1", "localhost", ".ts.net"],
    )
    app.extensions["store"], app.extensions["photos"] = store, photos
    tries, tries_lock = [], threading.Lock()

    # --- Security: runs around every request -------------------------------

    @app.before_request
    def guard():
        g.nonce = secrets.token_urlsafe(16)  # see headers() below
        request.host  # refuses (400) any address that is not in TRUSTED_HOSTS
        origin = request.headers.get("Origin")
        if request.method == "POST" and origin and urlsplit(origin).netloc != request.host:
            abort(403)  # the form or script was on some other site
        # Everything needs login unless listed here, so new pages start locked.
        if request.endpoint in ("login", "static") or session.get("logged_in"):
            return None
        if request.path.startswith("/api/"):
            return jsonify(error="login needed"), 401
        return redirect(url_for("login"))

    @app.after_request
    def headers(response):
        # The browser itself blocks anything that is not from this server.
        response.headers["Content-Security-Policy"] = (
            # CodeMirror adds its own styles; only code that knows this one-time code may.
            f"default-src 'none'; script-src 'self'; style-src 'self' 'nonce-{g.get('nonce', '')}';"
            " connect-src 'self';"
            " img-src 'self'; media-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        response.headers["Cache-Control"] = "no-store"  # leave no copies on disk
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return render_template("login.html")
        with tries_lock:
            now = time.monotonic()
            tries[:] = [t for t in tries if now - t < TRY_WINDOW]
            if len(tries) >= MAX_TRIES:
                return render_template("login.html", error="Too many tries. Wait 5 minutes."), 429
            tries.append(now)
        if not check_password_hash(store.get_setting("password"), request.form.get("password", "")):
            return render_template("login.html", error="Wrong password."), 401
        tries.clear()
        session["logged_in"] = True
        session.permanent = True
        return redirect(url_for("home"))

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # --- Pages ---------------------------------------------------------------

    @app.get("/")
    def home():
        return render_template("home.html", items=for_list(store.entries()))

    @app.get("/day/<day>")
    def day_page(day):
        d = parse_day(day)
        found = [e for e in store.entries() if e["written_at"].startswith(day)]
        return render_template("home.html", items=for_list(found), day=d)

    @app.get("/trash")
    def trash():
        return render_template("home.html", items=for_list(store.entries(trash=True)), trash=True)

    @app.post("/entries/<action>")
    def many_entries(action):
        """Delete, restore or erase every entry whose id was sent."""
        ids = request.form.getlist("id")
        if action == "delete":
            store.set_trash(ids, True)
        elif action == "restore":
            store.set_trash(ids, False)
            if len(ids) == 1:
                return redirect(url_for("entry_page", entry_id=ids[0]))
        elif action == "erase":
            erased, remaining = store.erase(ids)
            # Keep every photo that another entry, or its History, still mentions.
            unused = attached_names(erased) - attached_names(remaining)
            for file in list(photos.iterdir()):
                if file.name in unused:
                    file.unlink()
            return redirect(url_for("trash"))
        else:
            abort(404)
        return redirect(url_for("home"))

    @app.get("/new")
    def new():
        """Choose an id now, so that retrying the first save cannot make two entries."""
        return redirect(url_for("entry_page", entry_id=secrets.token_hex(8),
                                day=request.args.get("day")))

    @app.get("/entry/<entry_id>")
    def entry_page(entry_id):
        check_id(entry_id)
        entry = store.entry(entry_id)
        if entry["written_at"]:
            when = datetime.fromisoformat(entry["written_at"])
        else:
            day = parse_day(request.args["day"]) if "day" in request.args else date.today()
            when = datetime.combine(day, datetime.now().time().replace(microsecond=0))
        official = entry["saved_title"], entry["saved_text"]
        return render_template(
            "entry.html", entry=entry, when=when, trash=entry["trashed"],
            items=for_list(store.entries(trash=entry["trashed"])),
            # An unfinished draft or an empty entry opens ready for writing.
            editing=(entry["title"], entry["text"]) != official or not any(official))

    @app.get("/photo/<name>")
    def photo(name):
        kind = (PHOTO_TYPES | VIDEO_TYPES).get(Path(name).suffix.lower())
        if not kind:
            abort(404)
        # send_from_directory refuses names that point outside the photos folder.
        return send_from_directory(photos, name, mimetype=kind)

    @app.post("/api/photo")
    def add_photo():
        """Store one photo or video under a new name and return that name."""
        file = request.files["photo"]
        ending = photo_ending(file.stream.read(12))
        if not ending:
            return jsonify(error="Only png, jpg, gif, webp and mp4 files work."), 415
        file.stream.seek(0)
        name = f"{date.today()}-{secrets.token_hex(6)}{ending}"
        part = photos / (name + ".part")  # renamed when complete, so no half photos
        file.save(part)
        part.replace(photos / name)
        return jsonify(name=name)

    @app.post("/api/entry/<entry_id>")
    def save_entry(entry_id):
        check_id(entry_id)
        data = request.get_json()
        try:
            title, text, base = data["title"], data["text"], data["base"]
            written_at = datetime.fromisoformat(data["written_at"]).isoformat(timespec="seconds")
        except (KeyError, TypeError, ValueError):
            abort(400)
        if not (isinstance(title, str) and isinstance(text, str) and isinstance(base, int)):
            abort(400)
        saved, rev, title, text = store.save(entry_id, title, text, base, written_at,
                                             final=data.get("final") is True)
        # 409 means "conflict": the entry was changed somewhere else.
        return jsonify(rev=rev, title=title, text=text), 200 if saved else 409

    @app.get("/calendar/")
    @app.get("/calendar/<month>")
    def calendar_page(month=None):
        first = parse_day(month + "-01") if month else date.today().replace(day=1)
        return render_template(
            "calendar.html", first=first, today=date.today(),
            weeks=calendar.Calendar().monthdatescalendar(first.year, first.month),
            written={e["written_at"][:10] for e in store.entries()},
            before=first - timedelta(days=1), after=first + timedelta(days=31))

    # Search uses POST so the words stay out of browser history and server logs.
    @app.route("/search", methods=["GET", "POST"])
    def search():
        words = request.form.get("words", "").strip()
        results = []
        for e in store.entries() if words else []:
            everything = e["title"] + "\n" + e["text"]
            match = re.search(re.escape(words), everything, re.IGNORECASE)
            if match:
                start = max(0, match.start() - 60)
                results.append((for_list([e])[0], everything[start:match.end() + 60]))
        return render_template("search.html", words=words, results=results)

    @app.get("/history/<entry_id>")
    def history(entry_id):
        check_id(entry_id)
        return render_template("history.html", entry=store.entry(entry_id),
                               versions=store.versions(entry_id))

    @app.post("/history/<entry_id>/restore")
    def restore(entry_id):
        check_id(entry_id)
        for v in store.versions(entry_id):
            if str(v["id"]) == request.form.get("id"):
                # Restoring is a normal save, so what it replaces is kept too.
                store.save(entry_id, v["title"], v["text"], store.entry(entry_id)["rev"],
                           v["written_at"], final=True)
                store.set_trash([entry_id], False)
                return redirect(url_for("entry_page", entry_id=entry_id))
        abort(404)

    @app.route("/import", methods=["GET", "POST"])
    def import_page():
        """Keep the chosen zip next to the diary and show what importing it would do."""
        upload.unlink(missing_ok=True)
        if request.method == "GET":
            return render_template("import.html")
        request.files["zip"].save(upload)
        try:
            report = run_import(upload, store, photos, write=False)
        except zipfile.BadZipFile:
            upload.unlink()
            return render_template("import.html", report="This is not a complete zip file."), 400
        return render_template("import.html", report="\n".join(report), ready=True)

    @app.post("/import/run")
    def import_run():
        if not upload.exists():
            return redirect(url_for("import_page"))
        report = run_import(upload, store, photos, write=True)
        upload.unlink()
        return render_template("import.html", report="\n".join(report))

    @app.get("/help")
    def help_page():
        return render_template("help.html", path=store.path, photos=photos)

    @app.get("/export")
    def export():
        """A zip with one text file per entry, the photos, and every old version."""
        # A file, not memory, because photos can be large. It deletes itself when sent.
        output = tempfile.TemporaryFile(dir=photos.parent)
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
            for e in store.entries():
                name = e["written_at"][:16].replace("T", " ").replace(":", "") + " " + e["id"]
                z.writestr(f"entries/{name}.txt", (e["title"] + "\n\n" + e["text"]).lstrip("\n"))
            everything = [dict(row) for row in store.versions()]
            z.writestr("all-versions.json", json.dumps(everything, ensure_ascii=False, indent=1))
            for file in photos.iterdir():
                z.write(file, f"photos/{file.name}", zipfile.ZIP_STORED)
        output.seek(0)
        return send_file(output, as_attachment=True, download_name=f"diary-{date.today()}.zip")

    return app


def main():
    app = create_app(DIARY_DB)
    store = app.extensions["store"]
    while not store.get_setting("password"):
        first = getpass.getpass("Choose a diary password (typing is hidden): ")
        if len(first) >= 0 and first == getpass.getpass("Same password again: "):
            store.set_setting("password", generate_password_hash(first))
        else:
            print("Too short, or the two did not match. Try again.")
    print("Open http://127.0.0.1:5000 in your browser. Press Ctrl+C here to stop.")
    app.run(host="127.0.0.1", port=5000, debug=False)


if __name__ == "__main__":
    main()
