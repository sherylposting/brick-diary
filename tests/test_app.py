"""Run with: python -m unittest -v     Uses temporary databases with made-up text only."""
import io
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server
from werkzeug.wrappers import Response

from app import create_app
from import_journey import html_to_marks
from marks import summary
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

    def texts(self):
        return [v["text"] for v in self.store.versions(ID)]

    def test_everything_needs_login(self):
        self.save("secret words", 0)
        stranger = self.app.test_client()
        self.assertEqual(stranger.post(f"/api/entry/{ID}", json={"title": "", "text": "x", "base": 1}).status_code, 401)
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint in ("login", "static"):
                continue
            url = rule.rule.replace("<day>", "2026-01-15").replace("<entry_id>", ID).replace("<action>", "delete").replace("<month>", "2026-01")
            reply = stranger.open(url, method="GET" if "GET" in rule.methods else "POST")
            self.assertIn(reply.status_code, (302, 401), url)
            self.assertNotIn(b"secret", reply.data)
        self.assertEqual(self.texts(), ["secret words"])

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
        self.assertIn(b"not in the backup", self.client.get("/").data)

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

    def test_same_day_entries_stay_separate(self):
        for number in (1, 2):
            page = self.client.get("/new?day=2026-01-15", follow_redirects=True)
            self.assertIn(b"Thursday 15 January 2026", page.data)
            self.save(f"text {number}", 0, final=True, title=f"Title {number}", entry_id=page.request.path[7:])
        for url in ("/", "/day/2026-01-15"):
            page = self.client.get(url).data
            self.assertIn(b"Title 1", page)
            self.assertIn(b"Title 2", page)
        self.assertNotIn(b"Title 1", self.client.get("/day/2026-01-16").data)

    def test_title_changes_are_versioned_and_conflict(self):
        self.save("same", 0, title="One")
        self.save("same", 1, title="Two")
        self.assertEqual(self.save("same", 1, title="Three").status_code, 409)
        self.assertCountEqual([v["title"] for v in self.store.versions(ID)], ["One", "Two", "Three"])

    def test_emptied_entry_stays_in_list(self):
        self.save("precious", 0, final=True)
        self.save("", 1, final=True)
        self.assertIn(b"Untitled", self.client.get("/").data)
        self.assertEqual(self.store.entries(trash=True), [])

    def test_entry_in_trash_can_be_read_but_not_edited(self):
        self.save("precious", 0, final=True)
        self.save("precious draft", 1)
        self.client.post("/entries/delete", data={"id": ID})
        self.assertNotIn(b"precious", self.client.get("/").data)
        page = self.client.get(f"/entry/{ID}").data
        self.assertIn(b"precious draft</textarea>", page)
        self.assertNotIn(b"editor.js", page)
        self.client.post("/entries/restore", data={"id": ID})
        entry = self.store.entry(ID)
        self.assertEqual((entry["saved_text"], entry["text"]), ("precious", "precious draft"))

    def test_typing_in_open_tab_brings_entry_back_from_trash(self):
        self.save("a", 0, final=True)
        self.client.post("/entries/delete", data={"id": ID})
        self.assertEqual(self.save("a, still typing", 1).status_code, 200)
        self.assertFalse(self.store.entry(ID)["trashed"])

    def test_erase_removes_text_and_unused_photos_only(self):
        photos = self.app.extensions["photos"]
        for name in ("mine.png", "shared.png", "unrelated.png"):
            (photos / name).write_bytes(b"x")
        self.save("zebra-secret\n[photo: mine.png]\n[photo: shared.png]", 0, final=True)
        self.save("[photo: shared.png]", 0, final=True, entry_id="other-entry")
        self.save("only in history now", 1, final=True, entry_id="other-entry")
        self.client.post("/entries/erase", data={"id": ID})  # not in Trash, so refused
        self.assertEqual(self.store.entry(ID)["rev"], 1)
        self.client.post("/entries/delete", data={"id": ID})
        self.client.post("/entries/erase", data={"id": [ID, "other-entry"]})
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
        ids = {"id": ["entry-num-0", "entry-num-1", "unknown-id"]}
        self.client.post("/entries/delete", data=ids)
        self.assertEqual([e["title"] for e in self.store.entries()], ["T2"])
        self.client.post("/entries/restore", data={"id": [*ids["id"], "entry-num-2"]})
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

    def test_text_is_shown_as_text(self):
        self.save("<script>alert(1)</script>", 0, final=True)
        pages = [self.client.get(f"/entry/{ID}"), self.client.get(f"/history/{ID}"),
                 self.client.post("/search", data={"words": "ALERT"})]
        for page in pages:
            self.assertIn(b"&lt;script&gt;alert(1)", page.data)
            self.assertNotIn(b"<script>alert", page.data)

    def test_list_shows_no_marks(self):
        self.assertEqual(summary("", "## Big **day**\n02:03\n- a *b* ~~c~~ \\*d\\* 2 * 3\n[photo: p.png]"),
                         {"heading": "Big day", "snippet": "a b c *d* 2 * 3", "photos": 1, "videos": 0})
        self.assertEqual(summary("t", "[video: a.mp4]\n[file: b.MP4]\n[file: c.pdf]"),
                         {"heading": "t", "snippet": "", "photos": 0, "videos": 2})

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
        self.client.post("/entries/erase", data={"id": "entry-video"})
        self.assertTrue(path.exists())
        self.client.post("/entries/erase", data={"id": "entry-file"})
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
        for url in ("/login", "/", f"/entry/{ID}", "/calendar/", "/search", "/help", f"/history/{ID}"):
            policy = self.client.get(url).headers["Content-Security-Policy"]
            self.assertIn("default-src 'none'", policy)
            self.assertNotRegex(policy, r"http|\*")
        for file in [*SRC.glob("templates/*"), *SRC.glob("static/*.*")]:
            found = re.search(r"https?:|[\"'(]//", file.read_text(encoding="utf-8"))
            self.assertIsNone(found, file.name)
        library = (SRC / "static/vendor/codemirror.js").read_text(encoding="utf-8")
        for word in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "EventSource", "eval("):
            self.assertNotIn(word, library)

    def drive_browser(self, driver, failures=()):
        """Open the test entry in a hidden browser and let `driver` use the page."""
        bad = BadConnection(self.app, self.client.get_cookie("diary").value, driver, failures)
        server = make_server("127.0.0.1", 0, bad, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        browser = subprocess.Popen(
            [str(BROWSER), "--headless=new", f"--user-data-dir={self.folder / 'browser'}",
             "--no-first-run", "--disable-background-networking",
             f"http://127.0.0.1:{server.server_port}/entry/{ID}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.assertTrue(bad.finished.wait(40), "the browser never finished")
        finally:
            browser.terminate()
            browser.wait()
        return bad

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
    def test_real_browser_photos(self):
        """Paste, drag and choose a picture; a wrong file is refused with a message."""
        self.save("first line\nlast line", 0, final=True)
        result = self.drive_browser(PHOTO_DRIVER).result
        self.assertNotIn("error", result, result)
        text = self.store.entry(ID)["text"]
        photo = r"\[photo: [\d-]+-[0-9a-f]+\.png\]\n"
        self.assertRegex(text, rf"^first line\n{photo}{photo}\nlast line\n{photo}$")
        self.assertEqual(result["shown"], 3)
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
        elif path.startswith("/api/") and self.failures:
            if self.failures.pop(0) == "reply never arrives":
                Response.from_app(self.app, environ, buffered=True)
            reply = Response("connection problem", status=503)
        else:
            reply = Response.from_app(self.app, environ, buffered=True)
            if path == "/" or path.startswith("/entry/"):
                reply.set_data(reply.get_data().replace(
                    b"</body>", b'<script src="/driver.js"></script></body>'))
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
  idsForm.querySelector(".danger").click();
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

DRIVER_END = """
const report = (error) => fetch("/result", { method: "POST",
  body: JSON.stringify({ ...result, step, error: String(error), status: statusText.textContent }) });
setTimeout(() => report("this step took too long"), 15000);
steps[step]().catch(report);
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
