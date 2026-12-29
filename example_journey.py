"""Makes two zips of made-up entries in the same layout as a Journey export.

Run: python example_journey.py
"""
import json
import random
import zipfile

from fake_entries import sunset_png

# (id, date_journal, HTML, number of photos). The ids look like Journey's.
# date_journal counts milliseconds since 1970; all of these are in New York time.
EXAMPLES = [
    ("1602309821000-3fe0000000000001", 1602309821455,  # 10 October 2020, 02:03
     '<p dir="auto">Example Daily #1</p>\n<p dir="auto"></p>\n<p dir="auto">Could not sleep, so I '
     "<strong>reorganised</strong> the bookshelf &amp; made tea.</p>", 3),
    ("1602380400000-3fe0000000000002", 1602380400000,  # the same day, 21:40
     '<p dir="auto">Example Daily #2</p>\n<p dir="auto">To buy:</p>\n<ul><li>bread</li>'
     "<li><strong>good</strong> cheese</li><li>apples</li></ul>", 0),
    ("1614659400000-3fe0000000000003", 1614659400000,  # 1 March 2021, 23:30
     '<p dir="auto">Written just before midnight.</p>\n<p dir="auto"><br></p>\n'
     '<p dir="auto">In Bern it was already the next day.</p>', 1),
]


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


def make_example_zip(path):
    with zipfile.ZipFile(path, "w") as z:
        for entry_id, when, html, photo_count in EXAMPLES:
            photos = [f"{entry_id}-3fe000000000000{n}.png" for n in range(photo_count)]
            z.writestr(entry_id + ".json", journey_json(entry_id, when, html, photos))
            for n, name in enumerate(photos):
                z.writestr(name, sunset_png(320 + 80 * n, 200))


OPENERS = ["my room is SO cold", "ok so today was a lot", "i have become a soup person", "Ah. Hm",
           "nothing happened and it was great", "the bus betrayed me again", "guess who overslept"]
MIDDLES = ["So i finally handed in the lab report and it was fine actually. Then we got bubble tea "
           "and stayed at the library until they kicked us out.",
           "Tried to bake bread. It came out as a ROCK. Ate it anyway with way too much butter.",
           "Went for a walk by the river & saw a heron just standing there judging everyone.",
           "Movie night with Alex and Robin. We picked for an hour and then watched the first one lol.",
           "Cleaned the whole kitchen instead of studying. The kitchen is <strong>spotless</strong>. "
           "The exam is on thursday.",
           "It snowed!! Made a very small snowman and he fell over immediately."]
ENDINGS = ["ok gn", "Tomorrow i will be a functional person. Probably.", "anyway. sleep", "10/10 day"]
LISTS = [["laundry", "<strong>email prof</strong>", "buy oat milk"], ["eggs", "rice", "the good chili oil"]]


def make_big_zip(path, count=150):
    """Many entries over about two years, with typos, lists, photos and busy days."""
    pick = random.Random(128)  # a fixed seed makes the same zip every time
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


if __name__ == "__main__":
    make_example_zip("example-journey.zip")
    make_big_zip("example-journey-big.zip")
    print("Made example-journey.zip and example-journey-big.zip")
