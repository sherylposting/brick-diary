"""Run with: python -m unittest -v     Uses temporary databases with fake text only."""
import io
import json
import re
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
from marks import split_entry
from store import Store

HERE = Path(__file__).parent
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
        self.app = create_app(self.folder / "test.db", fake=True)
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
        self.assertIn(b"<p>precious draft</p>", page)
        self.assertNotIn(b"<textarea", page)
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

    def test_marks_are_found(self):
        self.assertEqual(split_entry("02:03\na **b** 2 ** 3\n- x\n- **y**\n[photo: p.png]\n"), [
            ("time", "02:03"),
            ("line", [(False, "a "), (True, "b"), (False, " 2 ** 3")]),
            ("list", [[(False, "x")], [(True, "y")]]),
            ("photo", "p.png"), ("line", [])])

    def test_photos_need_login_and_stay_in_their_folder(self):
        for name in ("a b.png", "bad.svg"):
            (self.app.extensions["photos"] / name).write_bytes(b"fake picture")
        self.save("[photo: a b.png]\n[photo: gone.png]", 0, final=True)
        page = self.client.get(f"/entry/{ID}").data
        self.assertIn(b'src="/photo/a%20b.png"', page)
        self.assertIn(b"Photo not found: gone.png", page)
        with self.client.get("/photo/a b.png") as reply:
            self.assertEqual((reply.data, reply.mimetype), (b"fake picture", "image/png"))
        self.assertEqual(self.app.test_client().get("/photo/a b.png").status_code, 302)
        for name in ("bad.svg", "gone.png", "..%5Ctest.db", "..%5Cx.png", "C:x.png"):
            self.assertEqual(self.client.get("/photo/" + name).status_code, 404, name)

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
        for file in [*HERE.glob("templates/*"), *HERE.glob("static/*")]:
            found = re.search(r"https?:|[\"'(]//", file.read_text(encoding="utf-8"))
            self.assertIsNone(found, file.name)

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser(self):
        """Failed saves, a conflict, Ctrl+S, click to edit, click off and the popup."""
        bad = BadConnection(self.app, self.client.get_cookie("diary_fake").value)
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
    """Sits between browser and app. Loses one save, then loses one reply."""

    def __init__(self, app, cookie):
        self.app, self.cookie = app, cookie
        self.failures = ["save never arrives", "reply never arrives"]
        self.result, self.finished = None, threading.Event()

    def __call__(self, environ, start_response):
        environ["HTTP_COOKIE"] = "diary_fake=" + self.cookie
        path = environ["PATH_INFO"]
        if path == "/driver.js":
            reply = Response(DRIVER, mimetype="text/javascript")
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


DRIVER = """
// Pressing Save reloads the page, so each load runs the next step.
const result = JSON.parse(sessionStorage.getItem("result") || "{}");
const step = Number(sessionStorage.getItem("step") || 0);
const type = (text) => { box.value = text; box.dispatchEvent(new Event("input")); };
const until = async (check) => { while (!check()) await new Promise(r => setTimeout(r, 50)); };
const nextLoad = () => {
  sessionStorage.setItem("result", JSON.stringify(result));
  sessionStorage.setItem("step", step + 1);
};
const reading = () => !reader.hidden && editor.hidden;
const clickOff = () => {
  document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  document.body.click();
};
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
  result.titleShown = reader.querySelector("h1").textContent === "My title"
    && timeline.querySelector(".current b + small, .current .words b").textContent === "My title";
  reader.querySelector("p").click();
  result.clickEdits = !reading() && box.selectionEnd === "first second mine".length;
  nextLoad();
  clickOff();
}, async () => {
  result.readAfterClickOff = reading();
  reader.click();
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
const report = (error) => fetch("/result", { method: "POST",
  body: JSON.stringify({ ...result, step, error: String(error), status: statusText.textContent }) });
setTimeout(() => report("this step took too long"), 15000);
steps[step]().catch(report);
"""

if __name__ == "__main__":
    unittest.main()
