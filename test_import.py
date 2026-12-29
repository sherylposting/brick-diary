"""Tests the Journey import with a made-up zip and a temporary diary."""
import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from fake_entries import sunset_png
from import_journey import html_to_marks, run
from store import Store


def entry(name, text, when, **more):
    return json.dumps({"id": f"fake-journey-{name}", "text": text, "date_journal": when, "timezone": "America/New_York",
                       "type": "html", "photos": [], "mood": 1, **more})


def make_fake_zip(path):
    with zipfile.ZipFile(path, "w") as z:
        # 1602309821455 is 06:03 on 10 October 2020 in London time, 02:03 in New York.
        z.writestr("b.json", entry("b", "<p>Later that day</p>", 1602380400000))
        z.writestr("a.json", entry("a", '<p dir="auto">Fake daily</p>\n<p dir="auto"></p>\n<p>Some <strong>bold '
                                   "</strong>text &amp; more</p><ul><li>one</li><li>two</li></ul>",
                                   1602309821455, photos=["a-1.png"]))
        # 23:30 on 1 March in New York is already 2 March in Bern.
        z.writestr("c.json", entry("c", "<p>Near midnight</p>", 1614659400000, photos=["gone.png"]))
        z.writestr("d.json", entry("d", "secret-words", 1614659400000)[:-1] + ',"address":,}')
        z.writestr("a-1.png", sunset_png(200, 120))


class ImportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.zip, self.db = self.folder / "journey.zip", self.folder / "diary" / "test.db"
        make_fake_zip(self.zip)

    def run_import(self, write):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            run(self.zip, self.db, write)
        return output.getvalue()

    def test_preview_changes_nothing_and_shows_no_writing(self):
        output = self.run_import(write=False)
        self.assertFalse(self.db.parent.exists())
        self.assertIn("Found 3 entries on 2 days, from 2020-10-10 to 2021-03-01", output)
        self.assertIn("d.json: cannot read", output)
        self.assertIn("gone.png is not in the zip", output)
        for words in ("Fake daily", "midnight", "secret-words"):
            self.assertNotIn(words, output)

    def test_import_twice(self):
        self.run_import(write=True)
        store = Store(str(self.db))
        first = store.entry("fake-journey-a")
        self.assertEqual(first["saved_text"],
                         "Fake daily\n\nSome **bold** text & more\n- one\n- two\n[photo: a-1.png]")
        # Two entries from the same day stay two entries.
        self.assertEqual([e["written_at"] for e in store.entries()],
                         ["2021-03-01T23:30:00", "2020-10-10T21:40:00", "2020-10-10T02:03:41"])
        self.assertEqual((self.db.parent / "photos" / "a-1.png").read_bytes(), sunset_png(200, 120))
        # An imported entry that was edited must survive a second import.
        store.save("fake-journey-a", "", "edited", first["rev"], first["written_at"], final=True)
        self.assertIn("Already imported: 3 entries", self.run_import(write=True))
        self.assertEqual(store.entry("fake-journey-a")["text"], "edited")
        self.assertEqual(len(store.entries()), 3)

    def test_html(self):
        for html, text in {
            "<p>a<br>b</p><p><br></p><p>c</p>": "a\nb\n\nc",
            "<p>a</p><p></p><p></p><p>b</p>": "a\n\n\nb",
            "<ul><li><p>x</p></li><li>y<ul><li>z</li></ul></li></ul><p>end</p>": "- x\n- y\n  - z\nend",
            "<ol><li>x</li><li>y</li></ol>": "1. x\n2. y",
            "<h2>Title</h2><p><b>a </b><b>b</b>c</p>": "**Title**\n**a b**c",
            '<p>see <a href="https://x.example">this</a></p>': "see this (https://x.example)",
            "<div><p>a</p></div><p>&lt;b&gt;</p>": "a\n<b>",
            "no tags": "no tags",
        }.items():
            self.assertEqual(html_to_marks(html)[0], text, html)


if __name__ == "__main__":
    unittest.main()
