"""Diary web app.  Fake entries: python app.py --fake    Real diary: python app.py"""
import calendar
import getpass
import json
import re
import secrets
import sys
import tempfile
import threading
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import (Flask, abort, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from marks import split_entry, summary
from store import Store

REAL_DB = Path.home() / "DiaryData" / "diary.db"  # outside the project and Git
FAKE_DB = Path(__file__).parent / "fake-data" / "fake.db"
# Not SVG: an SVG picture can contain scripts.
PHOTO_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp"}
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


def create_app(db_path, fake=False):
    app = Flask(__name__)
    store = Store(str(db_path))
    photos = Path(db_path).resolve().parent / "photos"  # next to the database
    photos.mkdir(exist_ok=True)
    if not store.get_setting("secret_key"):
        store.set_setting("secret_key", secrets.token_hex(32))
    app.config.update(
        SECRET_KEY=store.get_setting("secret_key"),  # signs the login cookie
        SESSION_COOKIE_NAME="diary_fake" if fake else "diary",
        SESSION_COOKIE_HTTPONLY=True,  # page scripts cannot read the cookie
        SESSION_COOKIE_SAMESITE="Strict",  # other sites cannot make use of it
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),  # counted from last use
        TRUSTED_HOSTS=["127.0.0.1", "localhost"],
    )
    app.extensions["store"], app.extensions["photos"] = store, photos
    tries, tries_lock = [], threading.Lock()

    @app.context_processor
    def for_every_template():
        return {"fake": fake}

    # --- Security: runs around every request -------------------------------

    @app.before_request
    def guard():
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
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self';"
            " img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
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

    @app.get("/deleted")
    def deleted():
        return render_template("home.html", items=for_list(store.entries(deleted=True)),
                               deleted=True)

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
            "entry.html", entry=entry, when=when, items=for_list(store.entries()),
            blocks=split_entry(entry["saved_text"]), photos={file.name for file in photos.iterdir()},
            # An unfinished draft or an empty entry opens ready for writing.
            editing=(entry["title"], entry["text"]) != official or not any(official))

    @app.get("/photo/<name>")
    def photo(name):
        kind = PHOTO_TYPES.get(Path(name).suffix.lower())
        if not kind:
            abort(404)
        # send_from_directory refuses names that point outside the photos folder.
        return send_from_directory(photos, name, mimetype=kind)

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
                return redirect(url_for("entry_page", entry_id=entry_id))
        abort(404)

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
    fake = "--fake" in sys.argv
    app = create_app(FAKE_DB if fake else REAL_DB, fake)
    store = app.extensions["store"]
    if fake:
        from fake_entries import add_fake_entries
        add_fake_entries(store, app.extensions["photos"])
        print("FAKE entries. The password is: fake")
    while not store.get_setting("password"):
        first = getpass.getpass("Choose a diary password (10+ characters, typing is hidden): ")
        if len(first) >= 10 and first == getpass.getpass("Same password again: "):
            store.set_setting("password", generate_password_hash(first))
        else:
            print("Too short, or the two did not match. Try again.")
    port = 5001 if fake else 5000
    print(f"Open http://127.0.0.1:{port} in your browser. Press Ctrl+C here to stop.")
    app.run(host="127.0.0.1", port=port, debug=False)


if __name__ == "__main__":
    main()
