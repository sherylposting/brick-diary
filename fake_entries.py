"""Made-up entries for trying the app. Used only by: python app.py --fake"""
import struct
import zlib
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

ENTRIES = {  # days ago: text
    1: "Fake entry. Rained all day. Made soup and finished the library book.",
    2: "Fake entry. Coffee with Alex at Café Zähringer.\n\nIdea: learn to bake bread.",
    3: "08:15\nFake entry with **bold words**, bullets and a photo.\n\nTo buy:\n- bread\n"
       "- **good** cheese\n- apples\n\n21:40\nWatched the sunset.\n[photo: fake-sunset.png]",
    5: "Fake entry. This looks like code but must show as plain text: <b>bold?</b>",
    12: "Fake entry. Long walk by the river. Saw a heron.",
    33: "Fake entry. First snow! Built a very small snowman.",
}


def sunset_png(width=480, height=270):
    """Draw a small orange-to-purple picture, so no real photo is needed."""
    rows = b""
    for y in range(height):
        color = bytes([250 - y // 2, 170 - y // 2, 80 + y // 3])
        rows += b"\0" + color * width

    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    size = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", size)
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def add_fake_entries(store, photos):
    picture = photos / "fake-sunset.png"
    if picture.exists():
        return  # already set up; keep whatever was typed while trying the app
    for days_ago, text in ENTRIES.items():
        day = (date.today() - timedelta(days=days_ago)).isoformat()
        if not store.versions(day):
            store.save(day, text, 0)
    store.set_setting("password", generate_password_hash("fake"))
    picture.write_bytes(sunset_png())
