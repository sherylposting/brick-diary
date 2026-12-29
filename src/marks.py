"""What Python needs to know about the marks in an entry. static/richtext.js draws them."""
import os
import re

# Not SVG: an SVG picture can contain scripts.
PHOTO_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp"}
VIDEO_TYPES = {".mp4": "video/mp4"}
# An mp4 names its exact kind in bytes 8 to 12. HEIC photos look similar but use other names.
MP4_KINDS = {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"MSNV"}


def photo_ending(start):
    """'.png' and so on, judged by the first 12 bytes of a file, or None."""
    if start.startswith(b"\x89PNG\r\n"):
        return ".png"
    if start.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if start.startswith(b"GIF8"):
        return ".gif"
    if start.startswith(b"RIFF") and start[8:12] == b"WEBP":
        return ".webp"
    if start[4:8] == b"ftyp" and start[8:12] in MP4_KINDS:
        return ".mp4"
    return None


ATTACHMENT_LINE = re.compile(r"\s*\[(?:photo|video|file): ([^\]/\\]+)\]\s*")
ATTACHED = re.compile(r"\[(?:photo|video|file): ([^\]/\\]+)\]")  # anywhere in a text
TIME = re.compile(r"\s*(\d\d:\d\d)\s*")


def attached_names(texts):
    """The names of all photos and files that these texts mention."""
    return {name for text in texts for name in ATTACHED.findall(text)}


def without_marks(line):
    """'- **a** \\*b\\*' becomes 'a *b*'."""
    line = re.sub(r"^\s*(- |> ?|#{1,3} )", "", line)
    for mark in (r"\*\*", "~~", r"\*"):
        line = re.sub(rf"(?<!\\){mark}(\S(?:.*?\S)?)(?<!\\){mark}", r"\1", line)
    return re.sub(r"\\([*~#>])", r"\1", line).strip()


def summary(title, text):
    """What the entry list shows: a heading, the start of the text, and what is attached."""
    lines = [without_marks(line) for line in text.split("\n")
             if line.strip() and not ATTACHMENT_LINE.fullmatch(line) and not TIME.fullmatch(line)]
    if not title and lines:
        title = lines.pop(0)  # like Journey, the first line stands in for a title
    names = [m[1] for m in map(ATTACHMENT_LINE.fullmatch, text.split("\n")) if m]
    endings = [os.path.splitext(name)[1].lower() for name in names]
    return {"heading": title[:80] or "Untitled", "snippet": " ".join(lines)[:120],
            "photos": sum(ending in PHOTO_TYPES for ending in endings),
            "videos": sum(ending in VIDEO_TYPES for ending in endings)}
