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
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import (Flask, abort, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from marks import split_entry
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
        return redirect(url_for("today"))

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # --- Pages ---------------------------------------------------------------

    @app.get("/")
    def today():
        return redirect(url_for("day_page", day=date.today().isoformat()))

    @app.get("/day/<day>")
    def day_page(day):
        d = parse_day(day)
        rev, text = store.current(day)
        return render_template("day.html", d=d, rev=rev, text=text,
                               before=d - timedelta(days=1), after=d + timedelta(days=1))

    @app.get("/read/<day>")
    def read_page(day):
        d = parse_day(day)
        return render_template("read.html", d=d, blocks=split_entry(store.current(day)[1]),
                               photos={file.name for file in photos.iterdir()},
                               before=d - timedelta(days=1), after=d + timedelta(days=1))

    @app.get("/photo/<name>")
    def photo(name):
        kind = PHOTO_TYPES.get(Path(name).suffix.lower())
        if not kind:
            abort(404)
        # send_from_directory refuses names that point outside the photos folder.
        return send_from_directory(photos, name, mimetype=kind)

    @app.post("/api/entry/<day>")
    def save_entry(day):
        parse_day(day)
        data = request.get_json()
        if not isinstance(data, dict) or not isinstance(data.get("text"), str) \
                or not isinstance(data.get("base"), int):
            abort(400)
        saved, rev, text = store.save(day, data["text"], data["base"])
        if saved:
            return jsonify(rev=rev)
        return jsonify(rev=rev, text=text), 409  # 409 means "conflict"

    @app.get("/calendar/")
    @app.get("/calendar/<month>")
    def calendar_page(month=None):
        first = parse_day(month + "-01") if month else date.today().replace(day=1)
        return render_template(
            "calendar.html", first=first, today=date.today(),
            weeks=calendar.Calendar().monthdatescalendar(first.year, first.month),
            written={row["day"] for row in store.entries()},
            before=first - timedelta(days=1), after=first + timedelta(days=31))

    # Search uses POST so the words stay out of browser history and server logs.
    @app.route("/search", methods=["GET", "POST"])
    def search():
        words = request.form.get("words", "").strip()
        results = []
        for row in reversed(store.entries()) if words else []:
            match = re.search(re.escape(words), row["text"], re.IGNORECASE)
            if match:
                start = max(0, match.start() - 60)
                results.append((row["day"], row["text"][start:match.end() + 60]))
        return render_template("search.html", words=words, results=results)

    @app.get("/history/<day>")
    def history(day):
        d = parse_day(day)
        return render_template("history.html", d=d, rev=store.current(day)[0],
                               versions=store.versions(day))

    @app.post("/history/<day>/restore")
    def restore(day):
        parse_day(day)
        for version in store.versions(day):
            if str(version["id"]) == request.form.get("id"):
                # Restoring is a normal save, so what it replaces is kept too.
                store.save(day, version["text"], store.current(day)[0])
                return redirect(url_for("day_page", day=day))
        abort(404)

    @app.get("/help")
    def help_page():
        return render_template("help.html", path=store.path, photos=photos)

    @app.get("/export")
    def export():
        """A zip with one text file per day, the photos, and every old version."""
        # A file, not memory, because photos can be large. It deletes itself when sent.
        output = tempfile.TemporaryFile(dir=photos.parent)
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
            for row in store.entries():
                z.writestr(f"entries/{row['day']}.txt", row["text"])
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
