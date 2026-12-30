"""Which photo and video files are allowed, and which ones an entry mentions."""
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


ATTACHED = re.compile(r"\[(?:photo|video|file): ([^\]/\\]+)\]")  # anywhere in a text


def attached_names(texts):
    """The names of all photos and files that these texts mention."""
    return {name for text in texts for name in ATTACHED.findall(text)}
