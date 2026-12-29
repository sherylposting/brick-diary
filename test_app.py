"""Run with: python -m unittest -v     Uses temporary databases with fake text only."""
import io
import json
import re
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

HERE = Path(__file__).parent
DAY = "2026-01-15"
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

    def save(self, text, base):
        return self.client.post(f"/api/entry/{DAY}", json={"text": text, "base": base})

    def texts(self):
        return [v["text"] for v in self.store.versions(DAY)]

    def test_everything_needs_login(self):
        self.save("secret words", 0)
        stranger = self.app.test_client()
        self.assertEqual(stranger.post(f"/api/entry/{DAY}", json={"text": "x", "base": 1}).status_code, 401)
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint in ("login", "static"):
                continue
            url = rule.rule.replace("<day>", DAY).replace("<month>", "2026-01")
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
        reply = self.client.post(f"/api/entry/{DAY}", json={"text": "x", "base": 0},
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

    def test_retry_after_lost_reply_makes_no_copy(self):
        self.save("hello", 0)
        self.assertEqual(self.save("hello", 0).status_code, 200)
        self.assertEqual(self.texts(), ["hello"])

    def test_cleared_entry_can_be_restored(self):
        self.save("precious", 0)
        self.save("", 1)
        old = next(v for v in self.store.versions(DAY) if v["text"] == "precious")
        self.client.post(f"/history/{DAY}/restore", data={"id": old["id"]})
        self.assertEqual(self.store.current(DAY)[1], "precious")

    def test_grouping_never_drops_text(self):
        for base, text in enumerate(["one", "one two", "one two three", "one three"]):
            self.save(text, base)
        self.assertEqual(self.texts(), ["one three", "one two three"])

    def test_text_is_shown_as_text(self):
        self.save("<script>alert(1)</script>", 0)
        pages = [self.client.get(f"/day/{DAY}"), self.client.get(f"/history/{DAY}"),
                 self.client.get(f"/read/{DAY}"),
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
        self.save("[photo: a b.png]\n[photo: gone.png]", 0)
        page = self.client.get(f"/read/{DAY}").data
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
        self.assertEqual(z.read(f"entries/{DAY}.txt"), b"other")
        self.assertEqual(z.read("photos/p.png"), b"fake picture")
        self.assertEqual(len(json.loads(z.read("all-versions.json"))), 2)

    def test_no_requests_to_other_sites(self):
        for url in ("/login", f"/day/{DAY}", "/calendar/", "/search", "/help", f"/read/{DAY}",
                    f"/history/{DAY}"):
            policy = self.client.get(url).headers["Content-Security-Policy"]
            self.assertIn("default-src 'none'", policy)
            self.assertNotRegex(policy, r"http|\*")
        for file in [*HERE.glob("templates/*"), *HERE.glob("static/*")]:
            found = re.search(r"https?:|[\"'(]//", file.read_text(encoding="utf-8"))
            self.assertIsNone(found, file.name)

    @unittest.skipUnless(BROWSER, "needs Chrome or Edge")
    def test_real_browser_failed_saves_and_conflict(self):
        """Types in a hidden browser while the 'connection' fails in two ways."""
        bad = BadConnection(self.app, self.client.get_cookie("diary_fake").value)
        server = make_server("127.0.0.1", 0, bad, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        browser = subprocess.Popen(
            [str(BROWSER), "--headless=new", f"--user-data-dir={self.folder / 'browser'}",
             "--no-first-run", "--disable-background-networking",
             f"http://127.0.0.1:{server.server_port}/day/{DAY}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.assertTrue(bad.finished.wait(60), "the browser never finished")
        finally:
            browser.terminate()
            browser.wait()
        added_time = bad.result.pop("time")
        self.assertRegex(added_time, r"^\n\n\d\d:\d\d\n$")
        self.assertEqual(bad.result, {"afterFailure": "first", "afterReconnect": "first second",
                                      "final": "first second mine\n\nfrom elsewhere"})
        self.assertEqual(bad.failures, [])
        self.assertEqual(self.store.current(DAY)[1], bad.result["final"] + added_time)
        # The retries added no copies. "from elsewhere" grew into the joined version.
        self.assertCountEqual(self.texts(), ["first second", "first second mine",
                                             "first second mine\n\nfrom elsewhere" + added_time])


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
            if path.startswith("/day/"):
                reply.set_data(reply.get_data().replace(
                    b"</body>", b'<script src="/driver.js"></script></body>'))
        return reply(environ, start_response)


DRIVER = """
const result = {};
const type = (text) => { box.value = text; box.dispatchEvent(new Event("input")); };
const until = async (check) => { while (!check()) await new Promise(r => setTimeout(r, 50)); };
(async () => {
  type("first");
  await until(() => statusText.textContent.startsWith("Not saved"));
  result.afterFailure = box.value;
  await until(() => !busy);
  await save();                    // this one is stored, but the reply is lost
  type("first second");            // keep typing before the retry
  await until(() => statusText.textContent === "Saved");
  result.afterReconnect = box.value;
  await fetch("/api/entry/" + box.dataset.day, {   // another window saves
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: "from elsewhere", base: rev }) });
  type("first second mine");
  await until(() => !conflictBox.hidden);
  document.getElementById("use-both").click();
  await until(() => statusText.textContent === "Saved");
  result.final = box.value;
  document.getElementById("add-time").click();
  result.time = box.value.slice(result.final.length);
  await until(() => statusText.textContent === "Saved");
  await fetch("/result", { method: "POST", body: JSON.stringify(result) });
})();
"""

if __name__ == "__main__":
    unittest.main()
