"""Copy entries from a Journey export (a zip of JSON files and photos) into the diary.

The Import page uses run_import(). It can also be run without the app:
Preview, changes nothing:   python import_journey.py journey.zip
Really import:              python import_journey.py journey.zip --write
Add --fake to use the test diary instead of the real one.

Everything is read from inside the JSON files; their names do not matter.
Reports contain only counts, dates and file names, never what you wrote.
"""
import argparse
import json
import re
import shutil
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from marks import PHOTO_TYPES
from store import Store

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | {"p", "div", "blockquote", "pre"}
LOST = {"i", "em", "u", "s", "del", "strike", "table", "img", "video", "audio"}


class ToMarks(HTMLParser):
    """Turns Journey's HTML into plain text with the diary's marks."""

    def __init__(self):
        super().__init__()
        self.lines, self.prefix, self.parts = [], "", []  # parts: [is bold, text]
        self.bold, self.hidden, self.after_br = 0, 0, False
        self.lists, self.links, self.lost = [], [], set()

    def end_line(self):
        line = ""
        for bold, text in self.parts:
            core = text.strip()
            if bold and core:  # "**word** " and not "**word **"
                start = text.index(core)
                text = text[:start] + "**" + core + "**" + text[start + len(core):]
            line += text
        self.lines.append((self.prefix + line).rstrip())
        self.prefix, self.parts, self.after_br = "", [], False

    def add(self, text):
        if not self.parts:
            text = text.lstrip()
        if not text:
            return
        if self.parts and self.parts[-1][0] == bool(self.bold):
            self.parts[-1][1] += text
        else:
            self.parts.append([bool(self.bold), text])
        self.after_br = False

    def handle_starttag(self, tag, attrs):
        if tag in LOST:
            self.lost.add(tag)
        if tag in BLOCKS or tag in ("li", "ul", "ol"):
            if self.parts:
                self.end_line()
        if tag in HEADINGS or tag in ("b", "strong"):
            self.bold += 1
        elif tag == "br":
            self.end_line()
            self.after_br = True
        elif tag in ("ul", "ol"):
            self.lists.append([tag, 0])
        elif tag == "li":
            kind = self.lists[-1] if self.lists else ["ul", 0]
            kind[1] += 1
            mark = "- " if kind[0] == "ul" else f"{kind[1]}. "
            self.prefix = "  " * (len(self.lists) - 1) + mark
        elif tag == "a":
            self.links.append(dict(attrs).get("href") or "")
        elif tag in ("script", "style"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in HEADINGS or tag in ("b", "strong"):
            self.bold = max(0, self.bold - 1)
        if tag == "a" and self.links:
            address = self.links.pop()
            if address and address not in "".join(text for _, text in self.parts):
                self.add(f" ({address})")
        elif tag in ("ul", "ol") and self.lists:
            self.lists.pop()
        elif tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        if tag in BLOCKS:
            # An empty <p> is a blank line, unless a <br> inside it already made one.
            empty_line = tag == "p" and not self.after_br and not self.lists
            if self.parts or self.prefix or empty_line:
                self.end_line()
            self.after_br = False
        elif tag == "li" and (self.parts or self.prefix):
            self.end_line()

    def handle_data(self, data):
        if not self.hidden:
            self.add(re.sub(r"[ \t\r\n]+", " ", data).replace("\xa0", " "))


def html_to_marks(html):
    """Return (text, names of formatting that could not be kept)."""
    parser = ToMarks()
    parser.feed(html)
    parser.close()
    if parser.parts or parser.prefix:
        parser.end_line()
    return "\n".join(parser.lines).strip("\n"), parser.lost


def local_time(milliseconds, zone):
    """When the entry was written, on the clock of the place it was written in."""
    moment = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=milliseconds)
    # Without a zone, astimezone(None) uses this PC's own timezone.
    return moment.astimezone(ZoneInfo(zone) if zone else None).replace(tzinfo=None)


def read_json(data):
    """Read one file. Journey sometimes leaves out a value, as in "address":, """
    text = data.decode("utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Quotes inside your writing are stored as \", so only field names match.
        return json.loads(re.sub(r'("\w+":)\s*(?=[,}])', r"\1null", text))


def read_zip(z):
    """Return (entries, files, notes). entries maps Journey's id to one entry."""
    files, entries = {}, {}
    notes = {"count": Counter(), "lost": Counter(), "problems": []}
    for info in z.infolist():
        if not info.is_dir():
            files[PurePosixPath(info.filename).name] = info
    for info in z.infolist():
        if info.is_dir() or not info.filename.lower().endswith(".json"):
            continue
        try:
            data = read_json(z.read(info))
            when = local_time(data["date_journal"], data.get("timezone"))
            text, kind = data["text"], data.get("type") or "no type"
            title, photos = data.get("title") or "", data.get("photos") or []
            entry_id = data.get("id") or PurePosixPath(info.filename).stem
            if not all(isinstance(x, str) for x in [text, title, entry_id, *photos]):
                raise TypeError("unexpected kind of value")
            if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", entry_id):
                raise ValueError("unexpected id")
        except Exception as error:  # list it and carry on with the others
            # Only the kind of error: its message could quote the entry.
            notes["problems"].append(f"{info.filename}: cannot read ({type(error).__name__})")
            continue
        if kind == "html":
            text, lost = html_to_marks(text)
            notes["lost"].update(lost)
        text = text.replace("\r\n", "\n").strip("\n")
        notes["count"][f"entries of type '{kind}'"] += 1
        if not data.get("timezone"):
            notes["count"]["entries without a timezone (this PC's is used)"] += 1
        if not text.strip() and not title and not photos:
            notes["count"]["empty entries, left out"] += 1
            continue
        lines = [text] if text else []
        for name in photos:
            word = "photo" if Path(name).suffix.lower() in PHOTO_TYPES else "file"
            lines.append(f"[{word}: {name}]")
            if word == "file":
                notes["count"]["attached files the diary cannot show (still copied)"] += 1
            if name not in files:
                notes["problems"].append(f"{info.filename}: {name} is not in the zip")
        entry = {"when": when.isoformat(timespec="seconds"), "title": title,
                 "text": "\n".join(lines), "photos": photos}
        if entries.get(entry_id, entry) != entry:
            notes["problems"].append(f"{info.filename}: another file has the same id, left out")
            continue
        entries[entry_id] = entry
    return entries, files, notes


def copy_photo(z, info, folder):
    """Copy one file out of the zip without ever replacing a different one."""
    name = PurePosixPath(info.filename).name
    if not re.fullmatch(r"[\w\-. ()]+", name):
        raise ValueError(f"unsafe file name: {name!r}")
    target = folder / name
    if target.exists():
        if target.stat().st_size != info.file_size:
            raise ValueError(f"a different {name} is already in the photos folder")
        return
    part = folder / (name + ".part")  # renamed when complete, so no half photos
    with z.open(info) as source, open(part, "wb") as output:
        shutil.copyfileobj(source, output)
    part.replace(target)


def run_import(zip_path, store, folder, write):
    """Preview or import, and return the report as a list of lines.

    store is the diary, or None to preview without one. folder is for the photos.
    """
    with zipfile.ZipFile(zip_path) as z:
        entries, files, notes = read_zip(z)
        todo = {i: e for i, e in entries.items() if not (store and store.versions(i))}
        wanted = {p for e in todo.values() for p in e["photos"] if p in files}
        size = sum(files[name].file_size for name in wanted) / 1e6
        dates = sorted(e["when"][:10] for e in entries.values())

        report = [f"Found {len(dates)} entries on {len(set(dates))} days"
                  + (f", from {dates[0]} to {dates[-1]}" if dates else "")]
        report += [f"  {count} {name}" for name, count in notes["count"].items()]
        report += [f"  {count} entries use <{tag}>, which is not kept"
                   for tag, count in notes["lost"].items()]
        report.append(f"To import: {len(todo)} entries and {len(wanted)} photos or files ({size:.1f} MB)")
        report.append(f"Already imported: {len(entries) - len(todo)} entries")
        report.append(f"Problems: {len(notes['problems'])}")
        report += ["  " + problem for problem in notes["problems"]]
        if not write:
            return report + ["This is only a preview. Nothing has been imported yet."]

        folder.mkdir(exist_ok=True)
        failed = []
        for entry_id, e in todo.items():
            try:
                for name in e["photos"]:  # photos first, so no entry lacks them
                    if name in files:
                        copy_photo(z, files[name], folder)
                saved, *_ = store.save(entry_id, e["title"], e["text"], 0, e["when"], final=True)
                stored = store.entry(entry_id)
                if not saved or (stored["saved_title"], stored["saved_text"]) != (e["title"], e["text"]):
                    raise ValueError("the diary does not hold the expected text")
            except (OSError, ValueError, zipfile.BadZipFile) as error:
                failed.append(f"{e['when']}: {error}")
        report.append(f"IMPORTED and checked: {len(todo) - len(failed)} entries. Failed: {len(failed)}")
        return report + ["  " + failure for failure in failed]


def main():
    from app import FAKE_DB, REAL_DB  # here, because app.py itself imports this file
    options = argparse.ArgumentParser(description="Import a Journey export into the diary.")
    options.add_argument("zip", help="the zip file from Journey")
    options.add_argument("--write", action="store_true", help="really import")
    options.add_argument("--fake", action="store_true", help="use the test diary")
    chosen = options.parse_args()
    db_path = FAKE_DB if chosen.fake else REAL_DB
    # A preview must not create the diary, so open it only if it exists.
    store = Store(str(db_path)) if chosen.write or db_path.exists() else None
    print("Diary:", db_path)
    print("\n".join(run_import(chosen.zip, store, db_path.parent / "photos", chosen.write)))


if __name__ == "__main__":
    main()
