"""Tests the Journey import with the made-up example entries and a temporary diary."""
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from werkzeug.security import generate_password_hash

from app import create_app
from import_journey import html_to_marks, read_json, run_import, to_marks
from tests.journey_zip import EXAMPLE_1, add_example, journey_json

FIRST = EXAMPLE_1[0]
SAME_DAY = ("1647308400000-3fe0000000000002", 1647308400000,  # 14 March 2022, 21:40 in New York
            '<p dir="auto">Example Daily #2</p>\n<ul><li>bread</li></ul>', 0)
LATE = ("1614659400000-3fe0000000000003", 1614659400000,  # 1 March 2021, 23:30; in London already the 2nd
        "<p>Written just before midnight.</p>", 1)


class ImportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.zip = self.folder / "journey.zip"
        with zipfile.ZipFile(self.zip, "w") as z:
            for example in (EXAMPLE_1, SAME_DAY, LATE):
                add_example(z, *example)
        self.app = create_app(self.folder / "diary" / "test.db")
        self.store, self.photos = self.app.extensions["store"], self.app.extensions["photos"]

    def run_import(self, write):
        return "\n".join(run_import(self.zip, self.store, self.photos, write))

    def test_problems_are_listed_without_showing_writing(self):
        with zipfile.ZipFile(self.zip, "a") as z:
            z.writestr("broken.json", '{"text":"secret-words"')
            z.writestr("no-photo.json", journey_json("fake-id-0004", 0, "secret-words", ["gone.png"]))
        report = self.run_import(write=False)
        self.assertIn("broken.json: cannot read", report)
        self.assertIn("gone.png is not in the zip", report)
        self.assertNotIn("secret-words", report)

    def test_import_twice(self):
        self.assertIn("IMPORTED and checked: 3 entries. Failed: 0", self.run_import(write=True))
        first = self.store.entry(FIRST)
        self.assertEqual(first["saved_text"].split("\n")[:3], [
            "Example Daily #1", "", "Could not sleep, so I **reorganised** the bookshelf & made tea."])
        self.assertEqual(first["saved_text"].count("[photo: "), 3)
        # Two entries from the same day stay two entries, in New York time.
        self.assertEqual([e["written_at"] for e in self.store.entries()],
                         ["2022-03-14T21:40:00", "2022-03-14T02:03:41", "2021-03-01T23:30:00"])
        with zipfile.ZipFile(self.zip) as z:
            pictures = [name for name in z.namelist() if name.endswith(".png")]
            self.assertEqual(len(pictures), 4)
            for name in pictures:
                self.assertEqual((self.photos / name).read_bytes(), z.read(name))
        # An imported entry that was edited must survive a second import.
        self.store.save(FIRST, "", "edited", first["rev"], first["written_at"], final=True)
        self.assertIn("Already imported: 3 entries", self.run_import(write=True))
        self.assertEqual(self.store.entry(FIRST)["text"], "edited")
        self.assertEqual(len(self.store.entries()), 3)

    def test_missing_values_are_accepted_and_text_is_untouched(self):
        data = read_json(rb'{"text":"a \"b\":, c \"d\":} :,","address":,"mood":}')
        self.assertEqual(data, {"text": 'a "b":, c "d":} :,', "address": None, "mood": None})

    def test_big_example(self):
        self.zip = Path(__file__).parent.parent / "example-journey-big.zip"
        report = self.run_import(write=False)
        self.assertIn("Found 151 entries", report)
        self.assertIn("Problems: 0", report)

    def test_videos_and_other_files(self):
        names = ["clip.mp4", "voice.mp3"]
        with zipfile.ZipFile(self.zip, "a") as z:
            z.writestr("v.json", journey_json("video-entry", 0, "<p>x</p>", names))
            for name in names:
                z.writestr(name, b"made up")
        report = self.run_import(write=True)
        self.assertEqual(self.store.entry("video-entry")["text"], "x\n[video: clip.mp4]\n[file: voice.mp3]")
        self.assertIn("1 attached files the diary cannot show", report)
        self.assertTrue(all((self.photos / name).exists() for name in names))

    def test_file_names_do_not_matter(self):
        renamed = self.folder / "renamed.zip"
        with zipfile.ZipFile(self.zip) as old, zipfile.ZipFile(renamed, "w") as new:
            for n, name in enumerate(old.namelist()):
                new.writestr(f"folder/{n}.json" if name.endswith(".json") else name, old.read(name))
        before = self.run_import(write=False)
        self.zip = renamed
        self.assertEqual(self.run_import(write=False), before)

    def test_import_page(self):
        self.store.set_setting("password", generate_password_hash("test password"))
        client = self.app.test_client()
        client.post("/login", data={"password": "test password"})
        upload = self.photos.parent / "journey-upload.zip"

        def send(content):
            return client.post("/import", data={"zip": (io.BytesIO(content), "any name.zip")})

        self.assertIn(b"not a complete zip", send(b"rubbish").data)
        self.assertIn(b"To import: 3 entries and 4 photos", send(self.zip.read_bytes()).data)
        self.assertEqual(self.store.entries(), [])
        client.get("/import")  # Cancel
        self.assertFalse(upload.exists())
        send(self.zip.read_bytes())
        self.assertIn(b"IMPORTED and checked: 3 entries", client.post("/import/run").data)
        self.assertFalse(upload.exists())
        self.assertIn("Example Daily #2", client.get("/api/entries").text)
        with client.get(f"/photo/{FIRST}-3fe0000000000000.png") as reply:
            self.assertEqual(reply.status_code, 200)

    def test_html(self):
        for html, text in {
            "<p>a<br>b</p><p><br></p><p>c</p>": "a\nb\n\nc",
            "<p>a</p><p></p><p></p><p>b</p>": "a\n\n\nb",
            "<ul><li><p>x</p></li><li>y<ul><li>z</li></ul></li></ul><p>end</p>": "- x\n- y\n  - z\nend",
            "<ol><li>x</li><li>y</li></ol>": "1. x\n2. y",
            "<h2>Title</h2><p><b>a </b><b>b</b>c</p>": "## Title\n**a b**c",
            "<p><b>a <i>b</i></b> <s>c</s><u>d</u></p>": "**a** ***b*** ~~c~~d",
            "<p><b>a</b><i>b</i></p>": "**a**b",
            "<blockquote><p>x</p><p>y</p></blockquote><p>z</p>": "> x\n> y\nz",
            "<p>*sigh* 5 * 3</p><p># of days</p><p>2 * 2</p>": "\\*sigh\\* 5 \\* 3\n\\# of days\n2 * 2",
            "<p><b>so*</b> tired</p>": "**so\\*** tired",
            '<p>see <a href="https://x.example">this</a></p>': "see this (https://x.example)",
            "<div><p>a</p></div><p>&lt;b&gt;</p>": "a\n<b>",
            "no tags": "no tags",
        }.items():
            self.assertEqual(html_to_marks(html)[0], text, html)


    def test_other_entry_types(self):
        self.assertEqual(to_marks("* a\n__b__ _c_ snake_case_name\n#### d", "markdown")[0],
                         "- a\n**b** *c* snake_case_name\n### d")
        self.assertEqual(to_marks("*sigh*\n# 1 fan\n2 * 2", "text")[0], "\\*sigh\\*\n\\# 1 fan\n2 * 2")
        self.assertEqual(to_marks("<p>a <b>b</b></p>", "no type")[0], "a **b**")


if __name__ == "__main__":
    unittest.main()
