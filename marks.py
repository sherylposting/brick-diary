"""Finds the few marks an entry can contain: **bold**, "- item", photos and times.

This only splits text into labelled pieces. templates/read.html makes the HTML,
and everything the entry contains is still shown as plain text there.
"""
import re

BOLD = re.compile(r"\*\*(\S(?:.*?\S)?)\*\*")
BULLET = re.compile(r"\s*- (.*)")
PHOTO = re.compile(r"\s*\[photo: ([^\]/\\]+)\]\s*")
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
