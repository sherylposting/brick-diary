"""Made-up entries for trying the app. Used only by: python app.py --fake"""
import struct
import zlib
from datetime import date, datetime, time, timedelta

from werkzeug.security import generate_password_hash

ENTRIES = [  # days ago, hour, title, text
    (1, 9, "Soup day", "Fake entry. Rained all day. Made soup and finished the library book."),
    (1, 22, "", "Fake entry without a title, later on the same day."),
    (2, 15, "Coffee with Alex", "Fake entry. Café Zähringer.\n\nIdea: learn to bake bread."),
    (3, 21, "Sunset", "Fake entry with **bold words**, bullets and a photo.\n\nTo buy:\n- bread\n"
     "- **good** cheese\n- apples\n\n[photo: fake-sunset.png]"),
    (5, 12, "", "Fake entry. This looks like code but must show as plain text: <b>bold?</b>"),
    (12, 17, "Heron!", "Fake entry. Long walk by the river."),
    (33, 8, "First snow", "Fake entry. Built a very small snowman."),
]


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


def add_fake_entries(store, photos):
    picture = photos / "fake-sunset.png"
    if picture.exists():
        return  # already set up; keep whatever was typed while trying the app
    for number, (days_ago, hour, title, text) in enumerate(ENTRIES):
        when = datetime.combine(date.today() - timedelta(days=days_ago), time(hour, 15))
        store.save(f"fake-entry-{number}", title, text, 0, when.isoformat(), final=True)
    store.set_setting("password", generate_password_hash("fake"))
    picture.write_bytes(sunset_png())
