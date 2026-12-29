"""Makes example-journey-big.zip: made-up entries in the same layout as a Journey export.

Run: python example_journey.py
"""
import json
import random
import struct
import zipfile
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


OPENERS = ["my room is SO cold", "ok so today was a lot", "i have become a soup person", "hello again",
           "nothing happened and it was great", "the bus betrayed me again", "guess who overslept"]
MIDDLES = ["So i finally handed in the lab report and it was fine actually. Then we got bubble tea "
           "and stayed at the library until they kicked us out.",
           "Tried to bake bread. It came out as a <em>rock</em>. *sigh* Ate it anyway with butter.",
           "Went for a walk by the river & saw a heron just standing there judging everyone.",
           "Movie night with Alex and Robin. We picked for an hour and then watched the first one lol.",
           "Cleaned the whole kitchen instead of studying. The kitchen is <strong>spotless</strong>. "
           "The exam is on thursday.",
           "It snowed!! Made a very small snowman and he fell over immediately."]
ENDINGS = ["ok gn", "Tomorrow i will be a functional person. Probably.", "anyway. sleep", "10/10 day"]
LISTS = [["laundry", "<strong>email prof</strong>", "buy oat milk"], ["eggs", "rice", "the good chili oil"]]


def make_big_zip(path, count=150):
    """Many entries over about two years, then Example Daily #1."""
    pick = random.Random(7)  # a fixed seed makes the same zip every time
    when = 1577900000000  # 1 January 2020
    with zipfile.ZipFile(path, "w") as z:
        for number in range(1, count + 1):
            when += pick.randint(3, 230) * 3600_000 + pick.randint(0, 3_599_999)
            entry_id = f"{when - 141}-3fe{pick.getrandbits(52):013x}"
            parts = [f"Daily #{number}", pick.choice(OPENERS), "", pick.choice(MIDDLES), "",
                     pick.choice(MIDDLES), "", pick.choice(ENDINGS)]
            html = "\n".join(f'<p dir="auto">{part}</p>' for part in parts)
            if number % 6 == 0:
                html += "\n<ul>" + "".join(f"<li>{x}</li>" for x in pick.choice(LISTS)) + "</ul>"
            photos = [f"{entry_id}-3fe{pick.getrandbits(52):013x}.png"
                      for _ in range(pick.choice([0, 0, 0, 1, 3]))]
            z.writestr(entry_id + ".json", journey_json(entry_id, when, html, photos))
            for name in photos:
                top = [pick.randint(60, 255) for _ in range(3)]
                z.writestr(name, sunset_png(pick.choice([240, 480]), 270, top))
        add_example(z, *EXAMPLE_1)


if __name__ == "__main__":
    make_big_zip("example-journey-big.zip")
    print("Made example-journey-big.zip")
