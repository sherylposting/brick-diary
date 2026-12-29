"""Helpers for the tests: made-up entries in the same layout as a Journey export."""
import json
import struct
import zlib

# (id, date_journal, HTML, number of photos). The ids look like Journey's.
# date_journal counts milliseconds since 1970; this is 14 March 2022, 02:03 in New York.
EXAMPLE_1 = ("1647237821000-3fe0000000000001", 1647237821000,
             '<p dir="auto">Example Daily #1</p>\n<p dir="auto"></p>\n<p dir="auto">Could not sleep, so I '
             "<strong>reorganised</strong> the bookshelf &amp; made tea.</p>", 3)


def sunset_png(width=480, height=270, top=(250, 170, 80)):
    """Draw a small picture that fades from one color, so no real photo is needed."""
    rows = b""
    for y in range(height):
        color = bytes([max(0, top[0] - y // 2), max(0, top[1] - y // 2), min(255, top[2] + y // 3)])
        rows += b"\0" + color * width

    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    size = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", size)
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def journey_json(entry_id, when, html, photos):
    data = {
        "text": html, "date_modified": when + 60000, "date_journal": when, "id": entry_id,
        "preview_text": "", "address": "", "music_artist": "", "music_title": "", "lat": 0.0,
        "lon": 0.0, "mood": 1, "label": "", "folder": "", "sentiment": 0,
        "timezone": "America/New_York", "favourite": False, "type": "html",
        "linked_account_id": "", "weather": {"id": 0, "degree_c": 14.4, "description": "Few clouds",
                                             "icon": "02n", "place": ""},
        "photos": photos, "tags": []}
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    text = text.replace("/", "\\/")  # Journey writes slashes this way
    # Some exports leave these two without any value.
    return text.replace('"address":""', '"address":').replace('"linked_account_id":""', '"linked_account_id":')


def add_example(z, entry_id, when, html, photo_count):
    photos = [f"{entry_id}-3fe000000000000{n}.png" for n in range(photo_count)]
    z.writestr(entry_id + ".json", journey_json(entry_id, when, html, photos))
    for n, name in enumerate(photos):
        z.writestr(name, sunset_png(320 + 80 * n, 200))
