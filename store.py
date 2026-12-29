"""All database code. No other file touches SQLite."""
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

GROUP_FOR = timedelta(minutes=10)

# Each row of "versions" is one saved version of one day's page.
# rev goes up by 1 on every save, so a browser can say which text it started from.
# is_conflict = 1 marks a text that was kept safe but is not the current page.
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS versions (
    id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,
    rev INTEGER NOT NULL,
    text TEXT NOT NULL,
    started_at TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    is_conflict INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS versions_by_day ON versions (day);
"""


def only_adds(old, new):
    """True if new is old with text inserted in one place and nothing removed."""
    same_start = len(os.path.commonprefix([old, new]))
    return len(new) >= len(old) and new.endswith(old[same_start:])


class Store:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        db = sqlite3.connect(path)
        db.executescript(SCHEMA)
        db.close()

    @contextmanager
    def _db(self):
        """Open the database for one all-or-nothing step, one request at a time."""
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        finally:
            db.close()  # after an error there was no COMMIT, so nothing changes

    def get_setting(self, name):
        with self._db() as db:
            row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
            return row["value"] if row else None

    def set_setting(self, name, value):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, value))

    def _current(self, db, day):
        """Return (row id, rev, text, started_at) of the current page."""
        row = db.execute(
            "SELECT id, rev, text, started_at FROM versions"
            " WHERE day = ? AND is_conflict = 0 ORDER BY id DESC LIMIT 1", (day,)).fetchone()
        return tuple(row) if row else (None, 0, "", None)

    def current(self, day):
        with self._db() as db:
            _, rev, text, _ = self._current(db, day)
            return rev, text

    def save(self, day, text, base):
        """Save text that was based on revision `base`.

        Returns (saved, rev, text) where rev and text describe the current page.
        saved is False if the page had changed since `base`; both texts are kept.
        """
        now = datetime.now()
        stamp = now.isoformat(timespec="seconds")
        with self._db() as db:
            row_id, rev, old, started = self._current(db, day)

            # Already stored, for example a retry after the first reply got lost.
            if text == old:
                return True, rev, old

            if base != rev:
                kept = db.execute("SELECT 1 FROM versions WHERE day = ? AND text = ?",
                                  (day, text)).fetchone()
                if not kept:
                    self._insert(db, day, rev, text, stamp, is_conflict=1)
                return False, rev, old

            recent = started and now - datetime.fromisoformat(started) < GROUP_FOR
            if recent and only_adds(old, text):
                db.execute("UPDATE versions SET rev = ?, text = ?, saved_at = ? WHERE id = ?",
                           (rev + 1, text, stamp, row_id))
            else:
                self._insert(db, day, rev + 1, text, stamp, is_conflict=0)
            return True, rev + 1, text

    def _insert(self, db, day, rev, text, stamp, is_conflict):
        db.execute("INSERT INTO versions (day, rev, text, started_at, saved_at, is_conflict)"
                   " VALUES (?, ?, ?, ?, ?, ?)", (day, rev, text, stamp, stamp, is_conflict))

    def entries(self):
        """Current text of every day that is not empty, oldest first."""
        with self._db() as db:
            return db.execute(
                "SELECT day, text FROM versions WHERE text != '' AND id IN"
                " (SELECT MAX(id) FROM versions WHERE is_conflict = 0 GROUP BY day)"
                " ORDER BY day").fetchall()

    def versions(self, day=None):
        """Every stored version, newest first, for one day or for all days."""
        with self._db() as db:
            return db.execute("SELECT * FROM versions WHERE ? IS NULL OR day = ?"
                              " ORDER BY day DESC, id DESC", (day, day)).fetchall()
