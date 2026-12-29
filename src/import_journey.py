"""Copy entries from a Journey export (a zip of JSON files and photos) into the diary.

The Import page uses run_import(). It can also be run without the app:
Preview, changes nothing:   python src/import_journey.py journey.zip
Really import:              python src/import_journey.py journey.zip --write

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

from marks import PHOTO_TYPES, VIDEO_TYPES
from store import Store

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | {"p", "div", "blockquote", "pre"}
MARKS = {"b": "**", "strong": "**", "i": "*", "em": "*", "s": "~~", "del": "~~", "strike": "~~"}
LOST = {"u", "table", "img", "video", "audio"}


def protect_start(line):
    """A line that only happens to start like a heading or quote gets a backslash."""
    return re.sub(r"^(\s*)(#{1,3} |>)", r"\1\\\2", line)


def protect_stars(text):
    return text.replace("*", "\\*").replace("~~", "\\~~")


def looks_marked(line):
    """Would the diary read stars or ~~ in this ordinary text as formatting?"""
    return bool(re.search(r"\*\S.*\*|~~\S.*~~", line))


class ToMarks(HTMLParser):
    """Turns Journey's HTML into the diary's Markdown."""

    def __init__(self):
        super().__init__()
        self.lines, self.prefix, self.parts = [], "", []  # parts: [marks, text]
        self.open = Counter()  # how many tags are open for each mark
        self.heading, self.quote, self.hidden, self.after_br = 0, 0, 0, False
        self.lists, self.links, self.lost = [], [], set()

    def end_line(self):
        raw = "".join(text for _, text in self.parts)
        protect = looks_marked(raw) or ("*" in raw and any(marks for marks, _ in self.parts))
        line = ""
        for marks, text in self.parts:
            if protect:
                text = protect_stars(text)
            core = text.strip()
            touching = line.endswith("*") and not text[:1].isspace()
            if marks and core and not touching:  # "**a***b*" would be unreadable
                start = text.index(core)  # "**word** " and not "**word **"
                text = (text[:start] + "".join(marks) + core + "".join(reversed(marks))
                        + text[start + len(core):])
            line += text
        if self.heading:
            line = "#" * min(self.heading, 3) + " " + line
        elif not self.prefix:
            line = protect_start(line)
        self.lines.append((("> " if self.quote else "") + self.prefix + line).rstrip())
        self.prefix, self.parts, self.after_br = "", [], False

    def add(self, text):
        if not self.parts:
            text = text.lstrip()
        if not text:
            return
        marks = [mark for mark in ("~~", "**", "*") if self.open[mark]]
        if self.parts and self.parts[-1][0] == marks:
            self.parts[-1][1] += text
        else:
            self.parts.append([marks, text])
        self.after_br = False

    def handle_starttag(self, tag, attrs):
        if tag in LOST:
            self.lost.add(tag)
        if tag in BLOCKS or tag in ("li", "ul", "ol"):
            if self.parts:
                self.end_line()
        if tag in MARKS:
            self.open[MARKS[tag]] += 1
        elif tag in HEADINGS:
            self.heading = int(tag[1])
        elif tag == "blockquote":
            self.quote += 1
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
        if tag in MARKS:
            self.open[MARKS[tag]] = max(0, self.open[MARKS[tag]] - 1)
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
            self.heading = 0
            self.quote = max(0, self.quote - (tag == "blockquote"))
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


def markdown_to_marks(text):
    """Other ways to write the same Markdown: '* item', '__bold__', '_italic_'."""
    text = re.sub(r"(?m)^(\s*)[*+] ", r"\1- ", text)
    text = re.sub(r"(?m)^#{4,6} ", "### ", text)
    text = re.sub(r"(?<!\w)__(\S(?:.*?\S)?)__(?!\w)", r"**\1**", text)
    return re.sub(r"(?<!\w)_(\S(?:.*?\S)?)_(?!\w)", r"*\1*", text)


def to_marks(text, kind):
    """Convert by what the entry is. Returns (text, formatting that is not kept)."""
    if kind == "html" or re.search(r"<(p|div|br|ul|ol|li|h[1-6]|strong|b|em|i)\b[^>]*>", text):
        return html_to_marks(text)
    if kind == "markdown":
        return markdown_to_marks(text), set()
    # Ordinary text: nothing in it was meant as formatting.
    lines = [protect_start(protect_stars(line) if looks_marked(line) else line)
             for line in text.split("\n")]
    return "\n".join(lines), set()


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
        text, lost = to_marks(text.replace("\r\n", "\n"), kind)
        notes["lost"].update(lost)
        text = text.strip("\n")
        notes["count"][f"entries of type '{kind}'"] += 1
        if not data.get("timezone"):
            notes["count"]["entries without a timezone (this PC's is used)"] += 1
        if not text.strip() and not title and not photos:
            notes["count"]["empty entries, left out"] += 1
            continue
        lines = [text] if text else []
        for name in photos:
            ending = Path(name).suffix.lower()
            word = "photo" if ending in PHOTO_TYPES else "video" if ending in VIDEO_TYPES else "file"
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
    from app import DIARY_DB  # here, because app.py itself imports this file
    options = argparse.ArgumentParser(description="Import a Journey export into the diary.")
    options.add_argument("zip", help="the zip file from Journey")
    options.add_argument("--write", action="store_true", help="really import")
    chosen = options.parse_args()
    # A preview must not create the diary, so open it only if it exists.
    store = Store(str(DIARY_DB)) if chosen.write or DIARY_DB.exists() else None
    print("Diary:", DIARY_DB)
    print("\n".join(run_import(chosen.zip, store, DIARY_DB.parent / "photos", chosen.write)))


if __name__ == "__main__":
    main()
