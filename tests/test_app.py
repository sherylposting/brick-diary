"""Run with: python -m unittest -v     Uses temporary databases with made-up text only."""
import io
import json
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server
from werkzeug.wrappers import Response

from app import DIARY_DB, OPEN_PAGES, create_app, main
from import_journey import html_to_marks
from store import Store
from tests.journey_zip import sunset_png

SRC = Path(__file__).parent.parent / "src"
ID = "entry-for-tests"
WHEN = "2026-01-15T21:40:00"
BROWSERS = [Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")]
BROWSER = next((b for b in BROWSERS if b.exists()), None)


class DiaryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.app = create_app(self.folder / "test.db")
        self.store = self.app.extensions["store"]
        self.store.set_setting("password", generate_password_hash("test password"))
        self.client = self.app.test_client()
        self.login(self.client)

    def login(self, client, password="test password"):
        return client.post("/login", data={"password": password})

    def save(self, text, base, final=False, title="", entry_id=ID):
        return self.client.post(f"/api/entry/{entry_id}", json={
            "title": title, "text": text, "base": base, "final": final, "written_at": WHEN})

    def move(self, action, ids):
        return self.client.post("/api/entries/" + action, json={"ids": ids if isinstance(ids, list) else [ids]})

    def texts(self):
        return [v["text"] for v in self.store.versions(ID)]

    def test_everything_needs_login(self):
        self.save("secret words", 0)
        stranger = self.app.test_client()
        self.assertEqual(stranger.post(f"/api/entry/{ID}", json={"title": "", "text": "x", "base": 1}).status_code, 401)
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint in OPEN_PAGES:
                continue
            url = rule.rule.replace("<day>", "2026-01-15").replace("<entry_id>", ID).replace("<action>", "delete").replace("<month>", "2026-01")
            reply = stranger.open(url, method="GET" if "GET" in rule.methods else "POST")
            self.assertIn(reply.status_code, (302, 401), url)
            self.assertNotIn(b"secret", reply.data)
        self.assertEqual(self.texts(), ["secret words"])

    def test_login_page_is_locked(self):
        """No buttons on the login page, and no way around it, also if you were logged in before."""
        for visit in (lambda: self.client.get("/login"), lambda: self.login(self.client, "wrong")):
            self.login(self.client)
            self.assertIn("<nav>", self.client.get("/").text)
            self.assertNotIn("<nav>", visit().text)
            self.assertEqual(self.client.get("/api/entries").status_code, 401)
            self.assertEqual(self.client.get("/").status_code, 302)

    def test_practice_diary_is_separate_and_new_each_time(self):
        used = []
        with (mock.patch("app.start", lambda path, port, test: used.append((path, path.parent.is_dir(), port, test))),
              mock.patch("sys.argv", ["app.py", "--test"])):
            main()
            main()
        for path, existed, port, test in used:
            self.assertEqual((existed, port, test), (True, 5001, True))
            self.assertNotEqual(path.parent, DIARY_DB.parent)
            self.assertFalse(path.parent.exists())  # deleted after stopping
        self.assertNotEqual(used[0][0], used[1][0])

    def test_closing_the_browser_logs_out(self):
        cookie = self.login(self.app.test_client()).headers["Set-Cookie"]
        self.assertIn("diary=", cookie)
        self.assertNotRegex(cookie, "(?i)expires|max-age")  # without these, a browser forgets it on closing

    def test_password_can_be_changed(self):
        def change(old, new, again):
            return self.client.post("/password", data={"old": old, "new": new, "again": again}).text
        self.assertIn("not your current", change("wrong", "new one", "new one"))
        self.assertIn("not the same", change("test password", "new one", "new two"))
        self.assertIn("not the same", change("test password", "", ""))
        self.assertEqual(self.login(self.app.test_client()).status_code, 302)  # so far nothing changed
        self.assertIn("is changed", change("test password", "new one", "new one"))
        self.assertEqual(self.login(self.app.test_client()).status_code, 401)
        self.assertEqual(self.login(self.app.test_client(), "new one").status_code, 302)

    def test_wrong_passwords_are_limited(self):
        stranger = self.app.test_client()
        for _ in range(5):
            self.assertEqual(self.login(stranger, "wrong").status_code, 401)
        self.assertEqual(self.login(stranger).status_code, 429)

    def test_phone_through_tailscale(self):
        # What Tailscale Serve passes on: the phone's address, and that it used https.
        phone = {"Host": "my-pc.tail1234.ts.net", "X-Forwarded-Proto": "https"}
        client = self.app.test_client()
        address = "https://my-pc.tail1234.ts.net"
        self.assertEqual(client.get("/", headers=phone, base_url=address).status_code, 302)  # to login
        reply = client.post("/login", data={"password": "test password"}, base_url=address,
                            headers={**phone, "Origin": address})
        self.assertIn("Secure", reply.headers["Set-Cookie"])
        entry = {"title": "", "text": "from phone", "base": 0, "written_at": WHEN}
        for origin, status in ((address, 200), ("https://other.tail1234.ts.net", 403)):
            reply = client.post(f"/api/entry/{ID}", json=entry, base_url=address,
                                headers={**phone, "Origin": origin})
            self.assertEqual(reply.status_code, status)
        for host in ("evil.example", "evil-ts.net", "my-pc.ts.net.evil.example"):
            self.assertEqual(client.get("/login", base_url="http://" + host).status_code, 400, host)
        self.assertNotIn("Secure", self.login(self.app.test_client()).headers["Set-Cookie"])

    def test_posts_from_other_sites_are_refused(self):
        reply = self.client.post(f"/api/entry/{ID}", json={"text": "x", "base": 0},
                                 headers={"Origin": "http://evil.example"})
        self.assertEqual(reply.status_code, 403)

    def test_two_windows_both_survive(self):
        self.save("start", 0)
        self.assertEqual(self.save("start, window A", 1).status_code, 200)
        reply = self.save("start, window B", 1)
        self.assertEqual(reply.status_code, 409)
        self.assertEqual(reply.json["text"], "start, window A")
        self.assertIn("start, window A", self.texts())
        self.assertIn("start, window B", self.texts())

    def test_open_tab_after_restoring_older_backup(self):
        self.assertEqual(self.save("not in the backup", 7).status_code, 200)
        self.assertEqual(self.store.entries()[0]["text"], "not in the backup")

    def test_retry_after_lost_reply_makes_no_copy(self):
        self.save("hello", 0)
        self.assertEqual(self.save("hello", 0).status_code, 200)
        self.assertEqual(self.texts(), ["hello"])

    def test_cleared_entry_can_be_restored(self):
        self.save("precious", 0)
        self.save("", 1)
        old = next(v for v in self.store.versions(ID) if v["text"] == "precious")
        self.client.post(f"/history/{ID}/restore", data={"id": old["id"]})
        self.assertEqual(self.store.entry(ID)["text"], "precious")

    def test_grouping_never_drops_text(self):
        for base, text in enumerate(["one", "one two", "one two three", "one three"]):
            self.save(text, base)
        self.assertEqual(self.texts(), ["one three", "one two three"])

    def test_save_and_draft_are_kept_apart(self):
        self.save("saved", 0)
        self.assertEqual(self.store.entry(ID)["saved_text"], "")
        self.save("saved", 1, final=True)
        self.save("saved and more", 1)  # only adds text, but must not change the saved one
        page = self.store.entry(ID)
        self.assertEqual((page["saved_text"], page["text"]), ("saved", "saved and more"))
        self.assertEqual(self.texts(), ["saved and more", "saved"])

    def test_title_changes_are_versioned_and_conflict(self):
        self.save("same", 0, title="One")
        self.save("same", 1, title="Two")
        self.assertEqual(self.save("same", 1, title="Three").status_code, 409)
        self.assertCountEqual([v["title"] for v in self.store.versions(ID)], ["One", "Two", "Three"])

    def test_emptied_entry_stays_in_list(self):
        self.save("precious", 0, final=True)
        self.save("", 1, final=True)
        self.assertEqual([e["id"] for e in self.client.get("/api/entries").json], [ID])
        self.assertEqual(self.store.entries(trash=True), [])

    def test_entry_in_trash_can_be_read(self):
        self.save("precious", 0, final=True)
        self.save("precious draft", 1)
        self.move("delete", ID)
        self.assertEqual(self.client.get("/api/entries").json, [])
        self.assertEqual(self.client.get("/api/entries?trash=yes").json[0]["text"], "precious draft")
        entry = self.client.get(f"/api/entry/{ID}").json
        self.assertEqual((entry["trashed"], entry["text"]), (True, "precious draft"))
        self.move("restore", ID)
        entry = self.store.entry(ID)
        self.assertEqual((entry["saved_text"], entry["text"]), ("precious", "precious draft"))

    def test_typing_in_open_tab_brings_entry_back_from_trash(self):
        self.save("a", 0, final=True)
        self.move("delete", ID)
        self.assertEqual(self.save("a, still typing", 1).status_code, 200)
        self.assertFalse(self.store.entry(ID)["trashed"])

    def test_erase_removes_text_and_unused_photos_only(self):
        photos = self.app.extensions["photos"]
        for name in ("mine.png", "shared.png", "unrelated.png"):
            (photos / name).write_bytes(b"x")
        self.save("zebra-secret\n[photo: mine.png]\n[photo: shared.png]", 0, final=True)
        self.save("[photo: shared.png]", 0, final=True, entry_id="other-entry")
        self.save("only in history now", 1, final=True, entry_id="other-entry")
        self.move("erase", ID)  # not in Trash, so refused
        self.assertEqual(self.store.entry(ID)["rev"], 1)
        self.move("delete", ID)
        self.move("erase", [ID, "other-entry"])
        self.assertEqual(self.texts(), [])
        self.assertEqual({f.name for f in photos.iterdir()}, {"shared.png", "unrelated.png"})
        self.assertNotIn(b"zebra-secret", Path(self.store.path).read_bytes())
        self.assertEqual(self.store.entry("other-entry")["text"], "only in history now")

    def test_entries_deleted_the_old_way_move_to_trash(self):
        self.save("old deleted text", 0, final=True)
        self.save("", 1, final=True)
        self.save("normal", 0, final=True, entry_id="normal-entry")
        db = sqlite3.connect(self.store.path)
        db.execute("ALTER TABLE entries DROP COLUMN trashed_at")
        db.close()
        for _ in range(2):
            store = Store(self.store.path)
            self.assertEqual([e["text"] for e in store.entries()], ["normal"])
            self.assertEqual([e["text"] for e in store.entries(trash=True)], ["old deleted text"])

    def test_delete_and_restore_several(self):
        for n in range(3):
            self.save(f"text {n}", 0, final=True, title=f"T{n}", entry_id=f"entry-num-{n}")
        ids = ["entry-num-0", "entry-num-1", "unknown-id"]
        self.move("delete", ids)
        self.assertEqual([e["title"] for e in self.store.entries()], ["T2"])
        self.move("restore", [*ids, "entry-num-2"])
        self.assertEqual([(e["title"], e["text"]) for e in self.store.entries()],
                         [("T0", "text 0"), ("T1", "text 1"), ("T2", "text 2")])
        self.assertEqual(len(self.store.versions("entry-num-2")), 1)

    def test_older_databases_are_upgraded(self):
        for has_save_button in (False, True):
            path = str(self.folder / f"old{has_save_button}.db")
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE versions (id INTEGER PRIMARY KEY, day TEXT NOT NULL,"
                       " rev INTEGER NOT NULL, text TEXT NOT NULL, started_at TEXT NOT NULL,"
                       " saved_at TEXT NOT NULL, is_conflict INTEGER NOT NULL"
                       + (", is_saved INTEGER NOT NULL DEFAULT 0)" if has_save_button else ")"))
            db.execute("CREATE INDEX versions_by_day ON versions (day)")
            for rev, text in ((1, "older"), (2, "newest")):
                db.execute("INSERT INTO versions (day, rev, text, started_at, saved_at, is_conflict)"
                           " VALUES ('2026-01-15', ?, ?, ?, ?, 0)", (rev, text, WHEN, WHEN))
            db.commit()
            db.close()
            for _ in range(2):  # opening it again must change nothing
                store = Store(path)
                entry = store.entry("day-2026-01-15")
                self.assertEqual((entry["text"], entry["written_at"], entry["rev"]), ("newest", WHEN, 2))
                self.assertEqual(entry["saved_text"], "" if has_save_button else "newest")
                self.assertEqual(len(store.versions()), 2)
            self.assertTrue(Path(path.replace(".db", "-before-upgrade.db")).exists())

    def test_text_is_never_html(self):
        self.save("<script>alert(1)</script>", 0, final=True)
        page = self.client.get(f"/history/{ID}").data
        self.assertIn(b"&lt;script&gt;alert(1)", page)
        self.assertNotIn(b"<script>alert", page)
        # The other pages are built by our scripts, so none of them may turn text into HTML.
        for file in SRC.glob("static/*.js"):
            self.assertNotRegex(file.read_text(encoding="utf-8"), r"innerHTML|outerHTML|insertAdjacentHTML|document\.write")

    def test_pages_contain_no_diary_text(self):
        """Only /api/ sends entries, so the phone can keep the pages without keeping your words."""
        self.save("secret words", 0, final=True, title="secret title")
        for url in ("/", "/trash", "/day/2026-01-15", "/new", f"/entry/{ID}", "/calendar/", "/calendar/2026-01", "/search"):
            reply = self.client.get(url)
            self.assertEqual(reply.status_code, 200)
            self.assertNotIn(b"secret", reply.data, url)

    def test_photos_need_login_and_stay_in_their_folder(self):
        for name in ("a b.png", "bad.svg"):
            (self.app.extensions["photos"] / name).write_bytes(b"fake picture")
        with self.client.get("/photo/a b.png") as reply:
            self.assertEqual((reply.data, reply.mimetype), (b"fake picture", "image/png"))
        self.assertEqual(self.app.test_client().get("/photo/a b.png").status_code, 302)
        for name in ("bad.svg", "gone.png", "..%5Ctest.db", "..%5Cx.png", "C:x.png"):
            self.assertEqual(self.client.get("/photo/" + name).status_code, 404, name)

    def test_videos(self):
        content = b"\0\0\0\x18ftypisom" + bytes(range(100))
        name = self.client.post("/api/photo", data={"photo": (io.BytesIO(content), "a.mp4")}).json["name"]
        self.assertTrue(name.endswith(".mp4"))
        # Skipping around in a video asks for a piece of the file.
        with self.client.get("/photo/" + name, headers={"Range": "bytes=12-15"}) as reply:
            self.assertEqual((reply.status_code, reply.data, reply.mimetype), (206, bytes(range(4)), "video/mp4"))
        self.assertEqual(self.app.test_client().get("/photo/" + name).status_code, 302)
        for word in ("video", "file"):  # "file" is what older imports wrote
            self.save(f"[{word}: {name}]", 0, final=True, entry_id="entry-" + word)
        self.store.set_trash(["entry-video", "entry-file"], True)
        path = self.app.extensions["photos"] / name
        self.move("erase", "entry-video")
        self.assertTrue(path.exists())
        self.move("erase", "entry-file")
        self.assertFalse(path.exists())

    def test_adding_photos(self):
        def send(content, name):
            return self.client.post("/api/photo", data={"photo": (io.BytesIO(content), name)})

        picture = sunset_png(20, 10)
        names = [send(picture, "image.jpg").json["name"] for _ in range(2)]
        self.assertEqual(len(set(names)), 2)  # the same name twice overwrites nothing
        folder = self.app.extensions["photos"]
        for name in names:
            self.assertRegex(name, r"^[\d-]{10}-[0-9a-f]{12}\.png$")  # what it is, not what it was called
            self.assertEqual((folder / name).read_bytes(), picture)
        for content in (b"<svg onload='x'/>", b"<html>", b"", b"\0\0\0\x18ftypheic"):
            self.assertEqual(send(content, "photo.png").status_code, 415)
        self.assertEqual(len(list(folder.iterdir())), 2)

    def test_export_has_entries_photos_and_versions(self):
        (self.app.extensions["photos"] / "p.png").write_bytes(b"fake picture")
        self.save("first", 0)
        self.save("other", 1)
        with self.client.get("/export") as reply:
            z = zipfile.ZipFile(io.BytesIO(reply.data))
        self.assertEqual(z.read(f"entries/2026-01-15 2140 {ID}.txt"), b"other")
        self.assertEqual(z.read("photos/p.png"), b"fake picture")
        self.assertEqual(len(json.loads(z.read("all-versions.json"))), 2)

    def test_no_requests_to_other_sites(self):
        for url in ("/login", "/", "/trash", "/new", f"/entry/{ID}", "/calendar/", "/search", "/help", "/phone", f"/history/{ID}"):
            policy = self.client.get(url).headers["Content-Security-Policy"]
            self.assertIn("default-src 'none'", policy)
            self.assertNotRegex(policy, r"http|\*")
        for file in [*SRC.glob("templates/*"), *SRC.glob("static/*.js"), *SRC.glob("static/*.css")]:
            found = re.search(r"https?:|[\"'(]//", file.read_text(encoding="utf-8"))
            self.assertIsNone(found, file.name)
        library = (SRC / "static/vendor/codemirror.js").read_text(encoding="utf-8")
        for word in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "EventSource", "eval("):
            self.assertNotIn(word, library)

    # --- The phone's copy -----------------------------------------------------------

    def test_changes_since_a_number(self):
        def since(number):
            answer = self.client.get(f"/api/changes?since={number}").json
            return [e["id"] for e in answer["entries"]], answer["gone"], answer["newest"]

        self.save("one", 0, entry_id="entry-one")
        self.save("two", 0, entry_id="entry-two")
        ids, gone, first = since(0)
        self.assertEqual((ids, gone), (["entry-one", "entry-two"], []))
        self.assertEqual(since(first), ([], [], first))
        self.save("one", 0, entry_id="entry-one")          # the same text again is not a change
        self.move("delete", ["entry-two", "no-such-entry"])
        ids, gone, second = since(first)
        self.assertEqual((ids, gone), (["entry-two"], []))
        self.save("one", 1, final=True, entry_id="entry-one")  # only marks it as saved
        self.move("erase", "entry-two")
        self.assertEqual(since(second)[:2], (["entry-one"], ["entry-two"]))
        self.assertEqual(since(0)[:2], (["entry-one"], ["entry-two"]))
        self.assertEqual(since(9999)[:2], (["entry-one"], ["entry-two"]))  # an older backup was put back
        everything = b"".join(file.read_bytes() for file in self.folder.glob("test.db*"))
        self.assertNotIn(b"two", everything.replace(b"entry-two", b""))   # only the id is left

    def test_a_diary_from_before_the_phone_is_copied_first(self):
        self.save("old words", 0)
        with self.store._db() as db:
            db.execute("DROP TABLE changes")
        self.assertFalse((self.folder / "test-before-phone.db").exists())
        entries, gone, _ = Store(self.store.path).changes(0)
        self.assertEqual([e["text"] for e in entries], ["old words"])
        copy = sqlite3.connect(self.folder / "test-before-phone.db")
        self.addCleanup(copy.close)
        self.assertEqual(copy.execute("SELECT text FROM versions").fetchall(), [("old words",)])
        self.assertEqual(copy.execute("SELECT name FROM sqlite_master WHERE name = 'changes'").fetchall(), [])

    def test_the_phone_may_send_a_photo_twice(self):
        def send(name):
            return self.client.post("/api/photo", data={"photo": (io.BytesIO(sunset_png(9, 9)), "blob"), "name": name})

        name = "2026-01-15-0123456789ab.png"
        self.assertEqual([send(name).json["name"], send(name).json["name"]], [name, name])
        self.assertEqual([file.name for file in self.app.extensions["photos"].iterdir()], [name])
        for bad in ("../test.db", "diary.db", "2026-01-15-0123456789ab.html", "a/2026-01-15-0123456789ab.png"):
            self.assertEqual(send(bad).status_code, 400)

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser_phone(self):
        """Copy the diary to a phone, then read, write and conflict while the PC is off."""
        self.save("one\n**bold**", 0, final=True, title="First", entry_id="first-entry")
        self.save("two", 0, final=True, entry_id="second-entry")
        self.save("gone", 0, final=True, entry_id="trash-entry")
        self.move("delete", "trash-entry")
        bad = self.drive_browser(PHONE_DRIVER, page="/phone", kind=PhoneConnection)
        result = bad.result
        self.assertNotIn("error", result, result)
        self.assertEqual(result, {
            "wrongAtStart": "Wrong password.", "copied": "3 entries are now on this phone.",
            "hidden": True, "wrongWhileOff": True, "list": ["First", "two"], "offline": "PC not reached",
            "trash": ["gone"], "written": ["/day/2026-01-15"], "needsPc": True,
            "savedOffline": "written on the phone", "waiting": "PC not reached · 2 waiting",
            "other": "changed on the PC", "mine": "changed on the phone", "synced": "1 sent, 0 received",
            "finalList": ["on the phone", "First", "restored on the PC"], "lockedAgain": True, "left": []})
        joined = "changed on the phone\n\nchanged on the PC"
        self.assertEqual(self.store.entry("first-entry")["saved_text"], joined)
        self.assertCountEqual([v["text"] for v in self.store.versions("first-entry")],
                              ["one\n**bold**", "changed on the phone", "changed on the PC", joined])
        self.assertEqual([e["id"] for e in self.store.entries(trash=True)], ["second-entry"])
        new = next(e for e in self.store.entries() if e["title"] == "on the phone")
        self.assertRegex(new["written_at"], r"^2026-01-16T")
        self.assertEqual([v["text"] for v in self.store.versions(new["id"])], ["written on the phone"])

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser_phone_bad_connection(self):
        """Requests and answers get lost during a sync. Nothing is lost, doubled or asked about."""
        self.save("on the PC", 0, final=True, entry_id="first-entry")
        lost = ["request", "answer", "", "answer", "request", "", "answer"]
        bad = self.drive_browser(PHONE_LOSSES_DRIVER, lost, page="/phone", kind=PhoneConnection)
        self.assertNotIn("error", bad.result, bad.result)
        self.assertEqual(bad.failures, [])
        self.assertEqual(bad.result, {"photoShown": True, "photoKept": True, "questions": 0, "moved": "2 waiting"})
        self.assertEqual([e["id"] for e in self.store.entries(trash=True)], ["first-entry"])
        (entry,) = self.store.entries()
        self.assertRegex(entry["text"], r"^hello\n\[photo: [\d-]+-[0-9a-f]+\.png\]\n more$")
        self.assertEqual([v["is_conflict"] for v in self.store.versions()], [0] * len(self.store.versions()))
        self.assertEqual(len(list(self.app.extensions["photos"].iterdir())), 1)

    def drive_browser(self, driver, failures=(), page=f"/entry/{ID}", kind=None, size="800,600"):
        """Open the test entry in a hidden browser and let `driver` use the page."""
        bad = (kind or BadConnection)(self.app, self.client.get_cookie("diary").value, driver, failures)
        server = make_server("127.0.0.1", 0, bad, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        browser = subprocess.Popen(
            [str(BROWSER), "--headless=new", f"--user-data-dir={self.folder / 'browser'}",
             "--no-first-run", "--disable-background-networking", f"--window-size={size}",
             f"http://127.0.0.1:{server.server_port}{page}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.assertTrue(bad.finished.wait(40), "the browser never finished")
        finally:
            browser.terminate()
            browser.wait()
        return bad

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser_pages(self):
        """The list, one day, a new entry, calendar, search, Trash, and an entry that cannot be loaded."""
        html = "<img src=x onerror=alert(1)><b>"
        self.save("## Big **day**\n02:03\n- a *b* ~~c~~ \\*d\\* 2 * 3\n[photo: p.png]\nnot in the preview", 0, final=True)
        self.save(html + " [a.c?]", 0, final=True, title=html, entry_id="html-entry")
        self.save("deleted words", 0, final=True, entry_id="deleted-entry")
        self.move("delete", "deleted-entry")
        self.client.post("/api/entry/older-entry", json={"title": "", "text": "older", "base": 0, "final": False,
                                                         "written_at": "2024-02-29T00:05:00"})
        result = self.drive_browser(PAGES_DRIVER).result
        self.assertNotIn("error", result, result)
        big = "15|Thu|Big day|21:40 · 1 photo|a b c *d* 2 * 3"
        with_html = f"15|Thu|{html}|21:40|{html} [a.c?]"
        self.assertEqual(result, {
            "when": "Thursday 15 January 2026, 21:40",
            "summary": {"heading": "t", "snippet": "", "photos": 0, "videos": 2}, "emoji": 80,
            "months": ["January 2026", "February 2024"],
            "list": [big, with_html, "29|Thu|older|00:05 · draft|"],
            "day": "15 January 2026", "dayList": [big, with_html], "trashLink": True,
            "newWhen": "Thursday 15 January 2026", "newIsWriting": True, "newSaved": True,
            "month": "January 2026", "blanks": 3, "days": 31, "written": ["/day/2026-01-15"],
            "around": ["/calendar/2025-12", "/calendar/2026-02"], "leapDays": 29,
            "found": [html], "foundPart": f"…{html}\n{html} [a.c?]…", "notFound": "Nothing found.", "address": "",
            "trashList": ["15|Thu|deleted words|21:40|"], "trashButtons": ["Restore", "Delete forever"],
            "trashReadOnly": True, "restored": True,
            "broken": True, "brokenLocked": True, "scrolled": 700, "scrollKept": 700})
        self.assertEqual(self.store.entries(trash=True), [])
        new = next(e for e in self.store.entries() if e["text"] == "for that day")
        self.assertRegex(new["id"], "^[0-9a-f]{16}$")
        self.assertRegex(new["written_at"], r"^2026-01-15T\d\d:\d\d:\d\d$")

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser_formatting(self):
        """What the import makes must look like Journey, and typing must be stored exactly."""
        text, _ = html_to_marks("<h2>Plan</h2><p>a <b>bold <i>both</i></b> *sigh* 5*3*2</p><p># not a "
                                "heading</p><ul><li>one</li></ul><blockquote>said</blockquote><p>&lt;b&gt;</p>")
        self.save(text + "\n[photo: gone.png]", 0, final=True)
        result = self.drive_browser(FORMAT_DRIVER).result
        self.assertNotIn("error", result, result)
        self.assertEqual(result["lines"], ["Plan", "a bold both *sigh* 5*3*2", "# not a heading", "• one",
                                           "said", "<b>", "Photo not found: gone.png"])
        self.assertEqual(result["bold"], ["bold", "both"])
        self.assertTrue(result["libraryStyled"])
        self.assertTrue(result["oneLineHigh"])
        self.assertEqual(result["activeLine"], "- one")
        self.assertEqual(result["plainShown"], result["stored"])
        self.assertEqual(self.store.entry(ID)["text"],
                         text.replace("- one", "- one\n- two **three**") + "\n[photo: gone.png]")

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser_hide_list(self):
        self.save("words", 0, final=True)
        for number in range(30):
            self.save("other words", 0, final=True, entry_id=f"entry-number-{number}")
        result = self.drive_browser(FOLD_DRIVER, size="1200,800").result
        self.assertNotIn("error", result, result)
        before, hidden, after_reload, shown = result["looks"]
        self.assertEqual(before[:2], ["«", True])
        self.assertEqual(hidden[:2], ["»", False])
        self.assertEqual(hidden[4:6], before[4:6])      # the arrow stays where it is
        self.assertGreater(hidden[6], 5)                # and does not cover the date
        self.assertGreater(hidden[2], before[2] + 250)  # the entry is wider
        self.assertEqual(after_reload, hidden)          # remembered
        self.assertEqual(shown, before)                 # also scrolled to the same place
        self.assertTrue(result["sameBox"])              # sliding did not redraw the text box
        self.assertTrue(result["onEntries"])            # the page with only the list always shows it

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser_lists(self):
        """Tab, Enter and Backspace in lists. | is the cursor, or two for a selection. Numbers follow by themselves."""
        cases = [
            # text before, keys, text after
            ("1. a|\n2. b\n3. c", "Enter", "1. a\n2. |\n3. b\n4. c"),                     # an item in the middle
            ("1. a\n2. b|\n3. c", "Tab", "1. a\n  1. b|\n2. c"),
            ("1. a\n  1. b|\n2. c", "Shift+Tab", "1. a\n2. b|\n3. c"),
            ("1. a\n2. b|\n  1. x\n  2. y\n3. c", "Tab", "1. a\n  1. b|\n    1. x\n    2. y\n2. c"),  # with its own items
            ("1. a\n  1. b|\n  2. c\n2. d", "Shift+Tab", "1. a\n2. b|\n  1. c\n3. d"),
            ("1. a\n|2. b\n3. c|\n4. d", "Tab", "1. a\n  |1. b\n  2. c|\n2. d"),              # several at once
            ("1. a\n|2. b\n|3. c\n4. d", "Delete", "1. a\n|2. c\n3. d"),                     # deleting one
            ("|1. a\n|2. b\n3. c", "Delete", "|1. b\n2. c"),
            ("1. a\n2. b|\n3. c", "Enter Enter", "1. a\n2. b\n|\n3. c"),                    # changed your mind
            ("1. a\n  1. b\n  2. |", "Enter", "1. a\n  1. b\n2. |"),
            ("1. a\n  1. |b", "Backspace Backspace", "1. a\n|b"),
            ("- a\n- b|", "Tab Enter", "- a\n  - b\n  - |"),
            ("1. a\n  - b|\n2. c", "Enter Shift+Tab", "1. a\n  - b\n- |\n2. c"),
            ("1. a|\n\n2. b", "Enter", "1. a\n2. |\n\n3. b"),
            ("9. a|\n10. b", "Enter", "9. a\n10. |\n11. b"),
            ("1. a\n2. b|\n3. c", "Tab Ctrl+z", "1. a\n2. b|\n3. c"),                      # undone in one step
            # Numbers you chose yourself stay.
            ("1. a|\n3. October\n5. October", "Enter", "1. a\n2. |\n3. October\n5. October"),
            ("3. October|\n5. October", "Enter x", "3. October\n4. x|\n5. October"),
            ("1. a|\nnote\n2. b", "Enter", "1. a\n2. |\nnote\n2. b"),
            ("1. a\n2|. b\n3. c", "5", "1. a\n25|. b\n26. c"),
            # Normal text.
            ("a|b", "Tab", "a\t|b"),
            ("|ab|", "Tab", "\t|ab|"),                                                    # not replaced by a tab
            ("\tab|", "Enter c Shift+Tab", "\tab\nc|"),
            ("ab|", "Shift+Tab", "ab|"),
            ("a|b", "Backspace", "|b"),
        ]
        self.save("1. a\n3. b\n3. c", 0, final=True)
        driver = LIST_DRIVER.replace("CASES", json.dumps([case[:2] for case in cases]))
        result = self.drive_browser(driver).result
        self.assertNotIn("error", result, result)
        for case, after in zip(cases, result["after"]):
            with self.subTest(before=case[0], keys=case[1]):
                self.assertEqual(after, case[2])
        self.assertEqual(result["opened"], "1. a\n3. b\n3. c")  # only looking at an entry changes nothing
        starts = [round(left) for line in result["places"] for left in line]
        self.assertEqual(len(set(starts)), 1, starts)  # a long item goes on below its own words, also with a dot
        self.assertGreater(result["nested"], starts[0] + 15)

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser_photos(self):
        """Paste, drag and choose a picture; a wrong file is refused with a message."""
        self.save("first line\nlast line", 0, final=True)
        result = self.drive_browser(PHOTO_DRIVER).result
        self.assertNotIn("error", result, result)
        text = self.store.entry(ID)["text"]
        photo = r"\[photo: [\d-]+-[0-9a-f]+\.png\]\n"
        self.assertRegex(text, rf"^first line\n{photo}{photo}\nlast line\n{photo}$")
        self.assertEqual(result["shown"], 3)
        self.assertEqual(result["dragging"], [True, "copy"])  # after "move", Windows deletes your original
        self.assertIn("notes.txt was not added: Only png", result["message"])
        self.assertEqual(len(list(self.app.extensions["photos"].iterdir())), 3)

    @unittest.skipUnless(BROWSER and shutil.which("ffmpeg"), "needs a browser, and ffmpeg to make a video")
    def test_real_browser_video(self):
        folder = self.app.extensions["photos"]
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=3:size=160x90:rate=10",
                        "-pix_fmt", "yuv420p", str(folder / "clip.mp4")], check=True)
        self.save("words\n[file: clip.mp4]\n[video: gone.mp4]", 0, final=True)
        result = self.drive_browser(VIDEO_DRIVER).result
        self.assertNotIn("error", result, result)
        self.assertEqual(result, {"width": 160, "skipped": 2, "stillReading": True, "sameWhileTyping": True,
                                  "missing": True, "added": True})

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser(self):
        """Failed saves, a conflict, Ctrl+S, click to edit, click off and the popup."""
        bad = self.drive_browser(DRIVER, ["save never arrives", "reply never arrives"])
        self.assertNotIn("error", bad.result, bad.result)
        self.assertEqual(bad.result, {"afterFailure": "first", "afterReconnect": "first second",
                                      "final": "first second mine\n\nfrom elsewhere",
                                      "popup": True, "popupClosed": True, "readAfterSave": True, "titleShown": True,
                                      "clickEdits": True, "readAfterClickOff": True,
                                      "popupClickOff": True, "readAfterDiscard": True,
                                      "ticked": True, "deletePopup": True, "listEmpty": True,
                                      "newDiscarded": True})
        self.assertEqual(bad.failures, [])
        final = bad.result["final"]
        self.assertEqual(self.store.entry(ID)["saved_text"], final)
        self.assertCountEqual([e["text"] for e in self.store.entries(trash=True)], [final, "brand new"])
        # The retries added no copies. "from elsewhere" grew into the joined version.
        # Then the discarded draft and the saved text put back after it.
        self.assertCountEqual(self.texts(), ["first second", "first second mine",
                                             final, final + "oops", final])


class BadConnection:
    """Sits between browser and app. Can lose a save or lose a reply."""

    def __init__(self, app, cookie, driver="", failures=()):
        self.app, self.cookie = app, cookie
        self.driver, self.failures = DRIVER_START + driver + DRIVER_END, list(failures)
        self.result, self.finished = None, threading.Event()

    def __call__(self, environ, start_response):
        environ["HTTP_COOKIE"] = "diary=" + self.cookie
        path = environ["PATH_INFO"]
        if path == "/driver.js":
            reply = Response(self.driver, mimetype="text/javascript")
        elif path == "/result":
            self.result = json.loads(environ["wsgi.input"].read(int(environ["CONTENT_LENGTH"])))
            self.finished.set()
            reply = Response("ok")
        elif path == "/api/entry/broken-entry":
            reply = Response("connection problem", status=503)
        elif path.startswith("/api/") and environ["REQUEST_METHOD"] == "POST" and self.failures:
            if self.failures.pop(0) == "reply never arrives":
                Response.from_app(self.app, environ, buffered=True)
            reply = Response("connection problem", status=503)
        else:
            reply = Response.from_app(self.app, environ, buffered=True)
            if reply.mimetype == "text/html":
                reply.set_data(reply.get_data().replace(
                    b"</body>", b'<script src="/driver.js"></script></body>'))
        return reply(environ, start_response)


class PhoneConnection(BadConnection):
    """The same for a phone, which logs in by itself. While the PC is "off", nothing gets an answer."""
    is_off = False

    def __call__(self, environ, start_response):
        path = environ["PATH_INFO"]
        if path in ("/driver.js", "/result"):
            return super().__call__(environ, start_response)
        if path in ("/test/off", "/test/on"):
            self.is_off = path == "/test/off"
            return Response("ok")(environ, start_response)
        failure = self.failures.pop(0) if self.failures and environ["REQUEST_METHOD"] == "POST" \
            and path.startswith("/api/") else ""
        reply = None
        if not self.is_off and failure != "request":
            reply = Response.from_app(self.app, environ, buffered=True)
        if reply is None or failure == "answer":
            environ["werkzeug.socket"].shutdown(socket.SHUT_RDWR)  # hang up without an answer
            raise ConnectionError("made up for this test")
        if reply.mimetype == "text/html":
            reply.set_data(reply.get_data().replace(b"</body>", b'<script src="/driver.js"></script></body>'))
        return reply(environ, start_response)


DRIVER_START = """
// Pressing Save reloads the page, so each load runs the next step.
const result = JSON.parse(sessionStorage.getItem("result") || "{}");
const step = Number(sessionStorage.getItem("step") || 0);
const type = (text) => view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } });
const until = async (check) => { while (!check()) await new Promise(r => setTimeout(r, 50)); };
const nextLoad = () => {
  sessionStorage.setItem("result", JSON.stringify(result));
  sessionStorage.setItem("step", step + 1);
};
const reading = () => editor.className === "reading" && !view.contentDOM.isContentEditable;
const clickLine = (number) => {   // at the right-hand end of that line
  const line = document.querySelectorAll(".cm-line")[number];
  const area = line.getBoundingClientRect();
  line.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: area.right - 3, clientY: area.top + 8 }));
};
const clickOff = () => {
  document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  document.body.click();
};
"""

DRIVER = """
const steps = [async () => {
  titleBox.value = "My title";
  type("first");
  await until(() => statusText.textContent.startsWith("Not saved"));
  result.afterFailure = box.value;
  await until(() => !busy);
  await send();                    // this one is stored, but the reply is lost
  type("first second");            // keep typing before the retry
  await until(() => statusText.textContent === "Draft saved");
  result.afterReconnect = box.value;
  await fetch("/api/entry/" + box.dataset.id, {   // another window saves
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: "", text: "from elsewhere", base: rev, written_at: box.dataset.written }) });
  type("first second mine");
  await until(() => !conflictBox.hidden);
  find("use-both").click();
  await until(() => statusText.textContent === "Draft saved");
  result.final = box.value;
  document.querySelector('a[href="/calendar/"]').click();
  result.popup = leaveDialog.open;
  find("leave-cancel").click();
  result.popupClosed = !leaveDialog.open;
  nextLoad();
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "s", ctrlKey: true }));
}, async () => {
  result.readAfterSave = reading();
  result.titleShown = titleBox.value === "My title" && titleBox.readOnly
    && timeline.querySelector(".current b + small, .current .words b").textContent === "My title";
  clickLine(0);
  result.clickEdits = !reading() && view.state.selection.main.head === "first second mine".length;
  nextLoad();
  clickOff();
}, async () => {
  result.readAfterClickOff = reading();
  clickLine(0);
  type(box.value + "oops");
  clickOff();
  result.popupClickOff = leaveDialog.open;
  nextLoad();
  find("leave-discard").click();
}, async () => {
  result.readAfterDiscard = reading() && !isDraft();
  selectButton.click();
  items[0].click();                // selects instead of opening
  await until(() => !actionButtons[0].disabled);
  result.ticked = checkbox(items[0]).checked && find("select-count").textContent === "1 selected";
  actionButtons[0].click();
  result.deletePopup = askDialog.open;
  nextLoad();
  find("ask-yes").click();
}, async () => {                   // now on the entry list
  result.listEmpty = items.length === 0;
  nextLoad();
  location.href = "/entry/another-new-entry";
}, async () => {                   // discarding a new entry puts it in Trash
  type("brand new");
  clickOff();
  nextLoad();
  find("leave-discard").click();
}, async () => {
  result.newDiscarded = items.length === 0;
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
}];
"""

PHONE_START = """
const turnPc = (state) => fetch("/test/" + state, { method: "POST" });
const ready = () => until(() => document.body.ariaBusy === "false");
const go = (address) => { nextLoad(); location.href = address; };
const headings = () => items.map((item) => item.querySelector(".words b").textContent);
const onPc = (address, data) => fetch(address, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
const keepOnPhone = async () => {
  await until(() => !find("keep").hidden);
  find("password").value = "test password";
  find("keep").requestSubmit();
  await until(() => find("progress").textContent.includes("on this phone."));
};
const typePassword = (password) => {
  document.querySelector("#lock input").value = password;
  document.querySelector("#lock form").requestSubmit();
};
const closeApp = () => { sessionStorage.removeItem("open"); go("/"); };
const pressSync = async () => {
  const answered = new Promise((done) => navigator.serviceWorker.addEventListener("message", done, { once: true }));
  syncButton.click();
  await answered;
  await until(() => !syncStatus.textContent.startsWith("Syncing"));
};
"""

FOLD_DRIVER = """
const place = (id) => find(id).getBoundingClientRect();
const look = () => [find("fold").textContent, find("list").checkVisibility({ visibilityProperty: true }),
                    document.querySelector("main").offsetWidth, find("list").scrollTop,
                    place("fold").left, place("fold").top, place("when").left - place("fold").right];
const slid = () => new Promise((done) => setTimeout(done, 500)); // the slide takes .25s
const steps = [async () => {
  find("list").scrollTop = 50; // the open entry is still in view
  result.looks = [look()];
  const box = document.querySelector("#rich .cm-content");
  find("fold").click();
  await slid();
  result.looks.push(look());
  result.sameBox = document.querySelector("#rich .cm-content") === box;
  nextLoad();
  location.reload();
}, async () => {
  result.looks.push(look());
  find("fold").click();
  await slid();
  result.looks.push(look());
  nextLoad();
  location.href = "/";
}, async () => {
  result.onEntries = find("list").checkVisibility({ visibilityProperty: true }) && items.length === 31 && find("fold").hidden;
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
}];
"""

PHONE_DRIVER = PHONE_START + """
const steps = [async () => {
  await until(() => !find("keep").hidden);
  find("password").value = "wrong";
  find("keep").requestSubmit();
  await until(() => find("progress").className === "bad");
  result.wrongAtStart = find("progress").textContent;
  await keepOnPhone();
  result.copied = find("progress").textContent.split(" Chrome may")[0];
  await turnPc("off");
  closeApp();
}, async () => {
  await until(() => find("lock"));
  await new Promise((done) => setTimeout(done, 300));
  result.hidden = !document.body.textContent.includes("First") && items.length === 0;
  typePassword("wrong");
  await until(() => find("lock").textContent.includes("Wrong password"));
  result.wrongWhileOff = items.length === 0;
  typePassword("test password");
  await ready();
  result.list = headings();
  await until(() => syncStatus.textContent.startsWith("PC not"));
  result.offline = syncStatus.textContent;
  go("/trash");
}, async () => {
  await ready();
  result.trash = headings();
  go("/calendar/2026-01");
}, async () => {
  await ready();
  result.written = [...document.querySelectorAll("td a.written")].map((link) => link.getAttribute("href"));
  result.needsPc = !await fetch("/history/first-entry").then(() => true, () => false);
  go("/new?day=2026-01-16");
}, async () => {
  await ready();
  titleBox.value = "on the phone";
  type("written on the phone");
  nextLoad();
  saveEntry();
}, async () => {
  await ready();
  result.savedOffline = reading() && box.value;
  go("/entry/first-entry");
}, async () => {
  await ready();
  clickLine(0);
  type("changed on the phone");
  nextLoad();
  saveEntry();
}, async () => {                   // the PC is on again, and was used too
  await ready();
  await until(() => syncStatus.textContent);
  result.waiting = syncStatus.textContent;
  await turnPc("on");
  await onPc("/api/entry/first-entry", { title: "First", text: "changed on the PC", base: 1, final: true,
                                         written_at: "2026-01-15T21:40:00" });
  await onPc("/api/entries/delete", { ids: ["second-entry"] });
  await onPc("/api/entry/trash-entry", { title: "", text: "restored on the PC", base: 1, final: true,
                                         written_at: "2026-01-15T21:40:00" });
  nextLoad();
  syncButton.click();              // loads the page again, because something was received
}, async () => {
  await ready();
  await until(() => !conflictBox.hidden);
  result.other = find("other").textContent.split("\\n")[1];
  result.mine = box.value;
  find("use-both").click();
  await until(() => statusText.textContent === "Draft saved");
  nextLoad();
  saveEntry();
}, async () => {
  await ready();
  await pressSync();
  result.synced = syncStatus.textContent;
  go("/");
}, async () => {
  await ready();
  result.finalList = headings();
  nextLoad();
  document.querySelector('form[action="/logout"] button').click();
}, async () => {
  await until(() => find("lock"));
  result.lockedAgain = items.length === 0;
  go("/phone");
}, async () => {
  await until(() => !find("kept").hidden);
  window.confirm = () => true;
  find("remove").click();
  await until(() => find("progress").textContent.startsWith("Removed"));
  result.left = [await indexedDB.databases(), await caches.keys(), await navigator.serviceWorker.getRegistrations()].flat();
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
}];
"""

PHONE_LOSSES_DRIVER = PHONE_START + """
const png = () => new Promise((done) => {
  const canvas = Object.assign(document.createElement("canvas"), { width: 9, height: 9 });
  canvas.getContext("2d").fillRect(0, 0, 5, 5);
  canvas.toBlob((blob) => done(new File([blob], "a.png", { type: "image/png" })));
});
const steps = [async () => {
  await keepOnPhone();
  go("/new");
}, async () => {
  await ready();
  type("hello");
  await until(() => statusText.textContent === "Draft saved");
  await addPhotos([await png()]);
  await until(() => document.querySelector("#rich img.photo")?.naturalWidth === 9);
  result.photoShown = true;
  await pressSync();               // the photo is lost, then its answer
  await pressSync();
  await pressSync();               // now the photo arrives, but the answer about the entry is lost
  type(box.value + " more");       // typing on after that must not look like a second window
  await until(() => statusText.textContent === "Draft saved");
  await pressSync();
  result.photoKept = (await (await caches.open("photos")).keys()).length === 1;
  nextLoad();
  saveEntry();
}, async () => {
  await ready();
  await source.move("delete", ["first-entry"]);
  await showSync();
  result.moved = syncStatus.textContent.split(" · ").at(-1);
  for (let i = 0; i < 9 && syncStatus.textContent !== "0 sent, 0 received"; i++) await pressSync();
  result.questions = (await source.entries()).filter((entry) => entry.is_double).length;
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
}];
"""

DRIVER_END = """
const report = (error) => fetch("/result", { method: "POST",
  body: JSON.stringify({ ...result, step, error: String(error), status: find("status")?.textContent, page: location.pathname }) });
setTimeout(() => report("this step took too long"), 15000);
// The page is busy until its script has fetched and drawn everything.
const isPhone = typeof phoneCopy !== "undefined"; // there, the page first waits for the password
until(() => isPhone || document.body.ariaBusy !== "true").then(() => steps[step]()).catch(report);
"""

PAGES_DRIVER = """
const texts = (selector, parent = document) => [...parent.querySelectorAll(selector)].map((each) => each.textContent);
const listTexts = () => items.map((item) => [texts(".date b", item), item.querySelector(".date").lastChild.data,
                                             ...texts(".words > *", item)].join("|"));
const go = (address) => { nextLoad(); location.href = address; };
const look = async (words) => {
  find("words").value = words;
  find("results").replaceChildren();
  document.querySelector("#search button").click();
  await until(() => find("results").children.length);
};
const steps = [async () => {
  result.when = find("when").textContent;
  result.summary = summary({ title: "t", text: "[video: a.mp4]\\n[file: b.MP4]\\n[file: c.pdf]" });
  const long = summary({ title: "\\u{1F600}".repeat(90), text: "" }).heading;
  result.emoji = long === "\\u{1F600}".repeat(80) ? 80 : long;
  go("/");
}, async () => {
  result.months = texts("#list h2");
  result.list = listTexts();
  go("/day/2026-01-15");
}, async () => {
  result.day = find("day").textContent;
  result.dayList = listTexts();
  result.trashLink = !find("trash-link").hidden;
  nextLoad();
  find("write-for-day").click();
}, async () => {
  result.newWhen = find("when").textContent.split(",")[0];
  result.newIsWriting = editor.className === "writing" && document.activeElement === view.contentDOM;
  type("for that day");
  nextLoad();
  saveEntry();
}, async () => {
  result.newSaved = reading() && box.value === "for that day";
  go("/calendar/2026-01");
}, async () => {
  result.month = find("month").textContent;
  result.blanks = [...find("weeks").rows[0].cells].filter((cell) => !cell.textContent).length;
  result.days = document.querySelectorAll("td a").length;
  result.written = [...document.querySelectorAll("td a.written")].map((link) => link.getAttribute("href"));
  result.around = [find("month-before"), find("month-after")].map((link) => link.getAttribute("href"));
  go("/calendar/2024-02");
}, async () => {
  result.leapDays = document.querySelectorAll("td a").length;
  go("/search");
}, async () => {
  await look("ONERROR");
  result.found = texts("#results h2 a");
  result.foundPart = texts("#results pre")[0];
  await look("abc?");
  result.notFound = find("results").textContent;
  result.address = location.search;
  go("/trash");
}, async () => {
  result.trashList = listTexts();
  selectButton.click();
  result.trashButtons = actionButtons.filter((button) => !button.hidden).map((button) => button.textContent);
  selectButton.click();
  nextLoad();
  items[0].click();
}, async () => {
  result.trashReadOnly = editor.className === "in-trash" && !view.contentDOM.isContentEditable
    && !find("save") && !find("delete") && typeof saveEntry === "undefined";
  nextLoad();
  document.querySelector('[data-entry-action="restore"]').click();
}, async () => {
  result.restored = reading() && box.value === "deleted words" && items.length === 5;
  go("/entry/broken-entry");
}, async () => {
  result.broken = document.querySelector("main .bad").textContent.includes("could not be loaded");
  result.brokenLocked = find("editor").hidden && find("box").readOnly;
  go("/entry/a-long-entry");
}, async () => {
  type("line\\n".repeat(200));
  await until(() => statusText.textContent === "Draft saved");
  scrollTo(0, 700);
  result.scrolled = scrollY;
  nextLoad();
  saveEntry();
}, async () => {
  result.scrollKept = scrollY;
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
}];
"""

FORMAT_DRIVER = """
const press = (key, more = {}) => view.contentDOM.dispatchEvent(
  new KeyboardEvent("keydown", { key, keyCode: key.toUpperCase().charCodeAt(0), bubbles: true, cancelable: true, ...more }));
const lineTexts = () => [...document.querySelectorAll(".cm-line")].map((line) => line.textContent);
const steps = [async () => {
  await until(() => document.querySelector("#rich .bad"));
  result.lines = lineTexts();
  result.bold = [...document.querySelectorAll(".fmt-bold")].map((b) => b.textContent);
  result.libraryStyled = getComputedStyle(document.querySelector(".cm-editor")).display === "flex";
  // A line with hidden marks must stay one line high.
  const heights = [...document.querySelectorAll(".cm-line")].map((line) => line.offsetHeight);
  result.oneLineHigh = heights[1] === heights[2];
  clickLine(3);
  await until(() => lineTexts()[3] !== "• one");
  result.activeLine = lineTexts()[3];
  press("Enter", { keyCode: 13 });
  document.execCommand("insertText", false, "two ");   // like real typing
  await until(() => box.value.includes("- two "));
  press("b", { ctrlKey: true });
  document.execCommand("insertText", false, "three");
  await until(() => box.value.includes("**three**"));
  await until(() => statusText.textContent === "Draft saved");
  result.stored = view.state.doc.toString();
  find("plain").click();
  result.plainShown = !box.hidden && richBox.hidden && box.value;
  find("plain").click();
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
}];
"""

LIST_DRIVER = """
const press = (key, more = {}) => view.contentDOM.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true,
  keyCode: { Tab: 9, Enter: 13, Backspace: 8, Delete: 46 }[key] || key.toUpperCase().charCodeAt(0), ...more }));
const steps = [async () => {
  await until(() => document.body.ariaBusy === "false");
  result.opened = box.value;
  clickLine(0);
  await until(() => editor.className === "writing" && view.hasFocus);
  result.after = [];
  for (const [before, keys] of CASES) {
    const [anchor, head = anchor] = [...before.matchAll(/[|]/g)].map((match, index) => match.index - index);
    type(before.replaceAll("|", ""));
    view.dispatch({ selection: { anchor, head } });
    for (const key of keys.split(" ")) {
      if (key.startsWith("Shift+")) press(key.slice(6), { shiftKey: true });
      else if (key.startsWith("Ctrl+")) press(key.slice(5), { ctrlKey: true });
      else if (key.length === 1) document.execCommand("insertText", false, key);
      else press(key);
      await new Promise((done) => setTimeout(done, 20));
    }
    const { from, to } = view.state.selection.main;
    const text = view.state.doc.toString();
    result.after.push(text.slice(0, from) + "|" + (from === to ? "" : text.slice(from, to) + "|") + text.slice(to));
  }
  const long = "long words ".repeat(40);
  type(`1. ${long}\n- ${long}\n  1. nested`);
  view.dispatch({ selection: { anchor: view.state.doc.length } }); // so the bullet is drawn as a dot
  await until(() => document.querySelector("#rich").textContent.includes("•"));
  // Where the words of a line begin, and where its second row begins.
  result.places = [1, 2].map((number) => {
    let place = view.state.doc.line(number).from + (number === 1 ? 3 : 2);
    const first = view.coordsAtPos(place, 1);
    while (view.coordsAtPos(place, 1).top < first.top + 5) place += 1;
    return [first.left, view.coordsAtPos(place, 1).left];
  });
  result.nested = view.coordsAtPos(view.state.doc.length - 6, 1).left;
  await until(() => statusText.textContent === "Draft saved");
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
}];
"""

VIDEO_DRIVER = """
const steps = [async () => {
  const video = document.querySelector("video");
  await until(() => video.readyState >= 1 && document.querySelector("#rich .bad"));
  result.width = video.videoWidth;
  result.missing = document.querySelector("#rich .bad").textContent.includes("gone.mp4");
  video.currentTime = 2;
  await new Promise((done) => { video.onseeked = done; });
  result.skipped = video.currentTime;
  video.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  result.stillReading = reading();
  clickLine(0);
  document.execCommand("insertText", false, " more");
  await until(() => box.value.startsWith("words more"));
  result.sameWhileTyping = document.querySelector("video") === video && video.currentTime === 2;
  const file = new File([await (await fetch(video.src)).blob()], "new.mp4");
  await addPhotos([file]);
  result.added = /^words more\\n\\[video: [\\w-]+\\.mp4\\]\\n/.test(box.value);
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
}];
"""

PHOTO_DRIVER = """
const steps = [async () => {
  const canvas = document.createElement("canvas");
  const picture = await new Promise((done) => canvas.toBlob(done));
  const withFile = (content, name) => {
    const data = new DataTransfer();
    data.items.add(new File([content], name, { type: content.type }));
    return data;
  };
  const added = (count) => until(() => !addingPhotos && box.value.split("[photo: ").length === count + 1);
  clickLine(0);
  view.contentDOM.dispatchEvent(new ClipboardEvent("paste",
    { bubbles: true, cancelable: true, clipboardData: withFile(picture, "a.png") }));
  await added(1);
  find("photo-files").files = withFile(picture, "b.png").files;
  find("photo-files").dispatchEvent(new Event("change"));
  await added(2);
  // Not a real DragEvent, because Chrome ignores dropEffect on a DataTransfer that a script made.
  const over = new Event("dragover", { bubbles: true, cancelable: true });
  over.dataTransfer = { types: ["Files"], dropEffect: "move" };
  view.contentDOM.dispatchEvent(over);
  result.dragging = [over.defaultPrevented, over.dataTransfer.dropEffect];
  const last = [...document.querySelectorAll(".cm-line")].at(-1).getBoundingClientRect();
  view.contentDOM.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true,
    clientX: last.right - 3, clientY: last.top + 8, dataTransfer: withFile(picture, "c.png") }));
  await added(3);
  await until(() => [...document.querySelectorAll(".photo")].every((image) => image.naturalWidth > 0));
  result.shown = document.querySelectorAll(".photo").length;
  await until(() => statusText.textContent === "Draft saved");
  await addPhotos([new File(["hello"], "notes.txt")]);
  result.message = statusText.textContent;
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
}];
"""

if __name__ == "__main__":
    unittest.main()
