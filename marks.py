"""Finds the few marks an entry can contain: **bold**, "- item", photos and times.

This only splits text into labelled pieces. templates/read.html makes the HTML,
and everything the entry contains is still shown as plain text there.
"""
import re

# Not SVG: an SVG picture can contain scripts.
PHOTO_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp"}

BOLD = re.compile(r"\*\*(\S(?:.*?\S)?)\*\*")
BULLET = re.compile(r"\s*- (.*)")
PHOTO = re.compile(r"\s*\[photo: ([^\]/\\]+)\]\s*")
ATTACHED = re.compile(r"\[(?:photo|file): ([^\]/\\]+)\]")  # anywhere in a text
TIME = re.compile(r"\s*(\d\d:\d\d)\s*")


def split_bold(line):
    """'a **b** c' becomes [(False, 'a '), (True, 'b'), (False, ' c')]."""
    # re.split puts what matched inside the brackets at every second place.
    return [(i % 2 == 1, part) for i, part in enumerate(BOLD.split(line)) if part]


def split_entry(text):
    """Return a list of (kind, content): 'photo', 'time', 'list' or 'line'."""
    blocks = []
    for line in text.split("\n"):
        if match := PHOTO.fullmatch(line):
            blocks.append(("photo", match[1]))
        elif match := TIME.fullmatch(line):
            blocks.append(("time", match[1]))
        elif match := BULLET.fullmatch(line):
            if not blocks or blocks[-1][0] != "list":
                blocks.append(("list", []))
            blocks[-1][1].append(split_bold(match[1]))
        else:
            blocks.append(("line", split_bold(line)))
    return blocks


def attached_names(texts):
    """The names of all photos and files that these texts mention."""
    return {name for text in texts for name in ATTACHED.findall(text)}


def summary(title, text):
    """What the entry list shows: a heading, the start of the text, photo count."""
    blocks = [line for line in text.split("\n")
              if line.strip() and not PHOTO.fullmatch(line) and not TIME.fullmatch(line)]
    lines = [BOLD.sub(r"\1", re.sub(r"^\s*- ", "", line)).strip() for line in blocks]
    if not title and lines:
        title = lines.pop(0)  # like Journey, the first line stands in for a title
    return {"heading": title[:80] or "Untitled", "snippet": " ".join(lines)[:120],
            "photos": sum(bool(PHOTO.fullmatch(line)) for line in text.split("\n"))}
