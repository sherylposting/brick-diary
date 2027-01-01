"""Diary web app. Run: python src/app.py     Add --test for a new, empty practice diary."""
import getpass
import hashlib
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

from flask import (Flask, abort, g, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from flask.sessions import SecureCookieSessionInterface
from werkzeug.security import check_password_hash, generate_password_hash

from import_journey import run_import
from marks import PHOTO_TYPES, VIDEO_TYPES, attached_names, photo_ending
from store import Store

DIARY_DB = Path.home() / "brick-diary-data" / "diary.db"  # outside the project and Git
OPEN_PAGES = ("login", "static", "phone", "offline_script", "manifest")  # no diary text in these
MAX_TRIES, TRY_WINDOW = 5, 300  # 5 wrong passwords per 300 seconds


def check_id(entry_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", entry_id):
        abort(404)


class LoginCookie(SecureCookieSessionInterface):
    """Over Tailscale (https) the cookie is marked Secure: never sent unencrypted."""

    def get_cookie_secure(self, app):
        return request.headers.get("X-Forwarded-Proto") == "https"


def create_app(db_path, test=False):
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
        TEST_DIARY=test,
        SESSION_COOKIE_NAME="diary-test" if test else "diary",  # so both can be logged in at once
        SESSION_COOKIE_HTTPONLY=True,  # page scripts cannot read the cookie
        SESSION_COOKIE_SAMESITE="Strict",  # other sites cannot make use of it
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),  # at most, if the browser stays open
        # Addresses the app answers to. Tailscale gives this PC a name ending in .ts.net.
        TRUSTED_HOSTS=["127.0.0.1", "localhost", ".ts.net"],
    )
    app.extensions["store"], app.extensions["photos"] = store, photos
    tries, tries_lock = [], threading.Lock()
    # What the phone stores to work without the PC. The version changes when any of it does.
    static = sorted(file for file in Path(app.static_folder).rglob("*") if file.is_file())
    phone_files = ["/", "/new", "/calendar/", "/search"] + [
        "/static/" + file.relative_to(app.static_folder).as_posix() for file in static]
    phone_version = hashlib.sha256(b"".join(
        file.read_bytes() for file in [*static, *sorted(Path(app.root_path, "templates").iterdir())])).hexdigest()

    # --- Security: runs around every request -------------------------------

    @app.before_request
    def guard():
        g.nonce = secrets.token_urlsafe(16)  # see headers() below
        request.host  # refuses (400) any address that is not in TRUSTED_HOSTS
        origin = request.headers.get("Origin")
        if request.method == "POST" and origin and urlsplit(origin).netloc != request.host:
            abort(403)  # the form or script was on some other site
        # Everything needs login unless listed here, so new pages start locked.
        if request.endpoint in OPEN_PAGES or session.get("logged_in"):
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
            " img-src 'self'; media-src 'self'; manifest-src 'self'; worker-src 'self';"
            " form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        response.headers["Cache-Control"] = "no-store"  # leave no copies on disk
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.route("/login", methods=["GET", "POST"])
    def login():
        session.clear()  # opening this page logs you out, so only the right password leads further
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
        session["logged_in"] = True  # the browser forgets this when you close it
        return redirect("/")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/password", methods=["GET", "POST"])
    def password():
        message = ""
        if request.method == "POST":
            old, new, again = (request.form.get(name, "") for name in ("old", "new", "again"))
            if not check_password_hash(store.get_setting("password"), old):
                message = "That is not your current password."
            elif not new or new != again:
                message = "The two new passwords are not the same."
            else:
                store.set_setting("password", generate_password_hash(new))
                message = "Your password is changed."
        return render_template("password.html", message=message)

    # --- Pages ---------------------------------------------------------------

    # These pages contain no diary text. Their scripts in static/ fetch the entries and build the
    # page in the browser, so that the same pages also work on the phone without the PC.

    @app.get("/")
    @app.get("/trash")
    @app.get("/day/<day>")
    def home(day=None):
        return render_template("home.html")

    @app.get("/new")
    @app.get("/entry/<entry_id>")
    def entry_page(entry_id=None):
        return render_template("entry.html")

    @app.get("/calendar/")
    @app.get("/calendar/<month>")
    def calendar_page(month=None):
        return render_template("calendar.html")

    @app.get("/search")
    def search():
        return render_template("search.html")

    # --- The phone: an offline app with its own copy (see static/phone-copy.js) --

    @app.get("/phone")
    def phone():
        return render_template("phone.html")

    @app.get("/offline.js")
    def offline_script():
        """Not under /static/, because it may only answer for addresses below its own."""
        return app.send_static_file("offline.js")

    @app.get("/manifest.json")
    def manifest():
        """Tells Chrome how to install the diary as an app."""
        name = "Brick Test Diary" if test else "Brick Diary"
        icons = [dict(src=f"/static/icon-{file}.png", sizes=f"{size}x{size}", type="image/png", purpose=use)
                 for file, size, use in ((192, 192, "any"), (512, 512, "any"), ("phone", 512, "maskable"))]
        return jsonify(name=name, short_name=name, start_url="/", scope="/", display="standalone",
                       background_color="#fff6f5", theme_color="#cf2b41", icons=icons)

    @app.get("/api/version")
    def version():
        return jsonify(version=phone_version, files=phone_files)

    @app.get("/api/changes")
    def changes():
        entries, gone, newest = store.changes(request.args.get("since", 0, type=int))
        return jsonify(entries=entries, gone=gone, newest=newest)

    # --- What those scripts ask for (see static/source.js) ---------------------

    @app.get("/api/entries")
    def entries():
        return jsonify(store.entries(trash="trash" in request.args))

    @app.post("/api/entries/<action>")
    def many_entries(action):
        """Delete, restore or erase every entry whose id was sent."""
        ids = request.get_json()["ids"]
        if action in ("delete", "restore"):
            store.set_trash(ids, action == "delete")
        elif action == "erase":
            erased, remaining = store.erase(ids)
            # Keep every photo that another entry, or its History, still mentions.
            unused = attached_names(erased) - attached_names(remaining)
            for file in list(photos.iterdir()):
                if file.name in unused:
                    file.unlink()
        else:
            abort(404)
        return jsonify(done=True)

    @app.get("/api/entry/<entry_id>")
    def entry(entry_id):
        check_id(entry_id)
        return jsonify(store.entry(entry_id))

    @app.get("/photo/<name>")
    def photo(name):
        kind = (PHOTO_TYPES | VIDEO_TYPES).get(Path(name).suffix.lower())
        if not kind:
            abort(404)
        # send_from_directory refuses names that point outside the photos folder.
        return send_from_directory(photos, name, mimetype=kind)

    @app.post("/api/photo")
    def add_photo():
        """Store one photo or video and return its name. Only the phone has already chosen a name."""
        file = request.files["photo"]
        ending = photo_ending(file.stream.read(12))
        if not ending:
            return jsonify(error="Only png, jpg, gif, webp and mp4 files work."), 415
        file.stream.seek(0)
        name = request.form.get("name") or f"{date.today()}-{secrets.token_hex(6)}{ending}"
        if not re.fullmatch(r"\d{4}-\d\d-\d\d-[0-9a-f]{12}\.(png|jpg|gif|webp|mp4)", name):
            abort(400)
        if (photos / name).exists():  # sent again because the first answer got lost
            return jsonify(name=name)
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
        return jsonify(rev=rev, title=title, text=text, conflict=not saved), 200 if saved else 409

    # --- Pages that Python fills in: they only work with the PC on ------------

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
    if "--test" in sys.argv:
        # A new, empty diary every time, in the PC's folder for temporary files. Ctrl+C deletes it.
        with tempfile.TemporaryDirectory(prefix="brick-diary-test-", ignore_cleanup_errors=True) as folder:
            start(Path(folder) / "diary.db", 5001, test=True)
    else:
        start(DIARY_DB, 5000)


def start(db_path, port, test=False):
    app = create_app(db_path, test)
    store = app.extensions["store"]
    while not store.get_setting("password"):
        first = getpass.getpass("Choose a diary password (typing is hidden): ")
        if len(first) >= 0 and first == getpass.getpass("Same password again: "):
            store.set_setting("password", generate_password_hash(first))
        else:
            print("Too short, or the two did not match. Try again.")
    print(f"{'TEST diary, new and empty. ' if test else ''}Open http://127.0.0.1:{port} in your browser."
          " Press Ctrl+C here to stop.")
    app.run(host="127.0.0.1", port=port, debug=False)


if __name__ == "__main__":
    main()
