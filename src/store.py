"""All database code. No other file touches SQLite."""
import os
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

GROUP_FOR = timedelta(minutes=10)

# entries: one row per diary entry. written_at is the date and time it shows.
#   trashed_at is empty (NULL) unless the entry is in Trash.
# versions: every stored title and text of an entry.
#   rev goes up by 1 on every save, so a browser can say what it started from.
#   is_conflict = 1 marks a text that was kept safe but is not the current one.
#   is_saved = 1 marks a text you pressed Save on. Everything else is a draft.
# changes: each entry's latest change number, so the phone can ask "what changed since number 1240?"
#   AUTOINCREMENT never uses a number twice. An erased entry keeps its number, but nothing else.
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries (id TEXT PRIMARY KEY, written_at TEXT NOT NULL, trashed_at TEXT);
CREATE TABLE IF NOT EXISTS versions (
    id INTEGER PRIMARY KEY,
    entry_id TEXT NOT NULL,
    rev INTEGER NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    started_at TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    is_conflict INTEGER NOT NULL,
    is_saved INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS versions_by_entry ON versions (entry_id);
CREATE TABLE IF NOT EXISTS changes (
    number INTEGER PRIMARY KEY AUTOINCREMENT, entry_id TEXT NOT NULL UNIQUE)
"""


def only_adds(old, new):
    """True if new is old with text inserted in one place and nothing removed."""
    same_start = len(os.path.commonprefix([old, new]))
    return len(new) >= len(old) and new.endswith(old[same_start:])


class Store:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with self._db() as db:
            columns = [row["name"] for row in db.execute("PRAGMA table_info(versions)")]
            has_changes = bool(db.execute("PRAGMA table_info(changes)").fetchall())
            if columns and "day" not in columns and not has_changes:
                self._copy_file("-before-phone.db")
            if "day" in columns:
                self._upgrade(db, columns)
            else:
                self._create_tables(db)
            if "trashed_at" not in [row["name"] for row in db.execute("PRAGMA table_info(entries)")]:
                self._add_trash(db)
            if not has_changes:
                db.execute("INSERT OR IGNORE INTO changes (entry_id) SELECT id FROM entries")

    def _copy_file(self, ending):
        """Keep the database as it was before an upgrade."""
        copy = os.path.splitext(self.path)[0] + ending
        if not os.path.exists(copy):
            shutil.copy2(self.path, copy)

    def _create_tables(self, db):
        for statement in SCHEMA.split(";"):
            db.execute(statement)

    def _upgrade(self, db, columns):
        """Older databases had one page per day. Turn each page into one entry."""
        self._copy_file("-before-upgrade.db")
        if "is_saved" not in columns:  # from before the Save button
            db.execute("ALTER TABLE versions ADD COLUMN is_saved INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE versions SET is_saved = 1 WHERE id IN"
                       " (SELECT MAX(id) FROM versions WHERE is_conflict = 0 GROUP BY day)")
        db.execute("ALTER TABLE versions RENAME TO old_versions")
        self._create_tables(db)
        # The page's day, with the time of day it was first saved.
        db.execute("INSERT INTO entries (id, written_at) SELECT 'day-' || day, day || substr(MIN(saved_at), 11)"
                   " FROM old_versions GROUP BY day")
        db.execute("INSERT INTO versions SELECT id, 'day-' || day, rev, '', text, started_at,"
                   " saved_at, is_conflict, is_saved FROM old_versions")
        db.execute("DROP TABLE old_versions")

    def _add_trash(self, db):
        """Deleting used to empty an entry. Move those to Trash with their text back."""
        stamp = datetime.now().isoformat(timespec="seconds")
        db.execute("ALTER TABLE entries ADD COLUMN trashed_at TEXT")
        for row in db.execute("SELECT id FROM entries").fetchall():
            newest, saved = self._newest(db, row["id"]), self._newest(db, row["id"], only_saved=True)
            filled = db.execute("SELECT * FROM versions WHERE entry_id = ? AND is_conflict = 0"
                                " AND title || text != '' ORDER BY id DESC LIMIT 1", (row["id"],)).fetchone()
            empty = not any(v and v["title"] + v["text"] for v in (newest, saved))
            if empty and filled:
                self._insert(db, row["id"], newest["rev"] + 1, filled["title"], filled["text"], stamp, 0, 1)
                db.execute("UPDATE entries SET trashed_at = ? WHERE id = ?", (stamp, row["id"]))

    @contextmanager
    def _db(self):
        """Open the database for one all-or-nothing step, one request at a time."""
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA secure_delete = ON")  # blank out erased text in the file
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

    def _newest(self, db, entry_id, only_saved=False):
        """The newest version of an entry, or None if there is none."""
        return db.execute(
            "SELECT * FROM versions WHERE entry_id = ? AND is_conflict = 0 AND is_saved >= ?"
            " ORDER BY id DESC LIMIT 1", (entry_id, int(only_saved))).fetchone()

    def _changed(self, db, entry_id):
        """Give the entry the next change number."""
        db.execute("INSERT OR REPLACE INTO changes (entry_id) VALUES (?)", (entry_id,))

    def changes(self, since):
        """What the phone does not have yet: (entries, ids of erased entries, newest number)."""
        with self._db() as db:
            newest = db.execute("SELECT MAX(number) FROM changes").fetchone()[0] or 0
            if since > newest:
                since = 0  # an older backup was put back, so send everything
            ids = [row["entry_id"] for row in db.execute(
                "SELECT entry_id FROM changes WHERE number > ? ORDER BY number", (since,))]
            entries = [self._entry(db, entry_id) for entry_id in ids]
        return ([e for e in entries if e["written_at"]],
                [e["id"] for e in entries if not e["written_at"]], newest)

    def entry(self, entry_id):
        """What the entry page shows. An unknown id is a new, empty entry."""
        with self._db() as db:
            return self._entry(db, entry_id)

    def _entry(self, db, entry_id):
        row = db.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        newest = self._newest(db, entry_id)
        saved = self._newest(db, entry_id, only_saved=True)
        return {"id": entry_id,
                "written_at": row["written_at"] if row else None,
                "trashed": bool(row and row["trashed_at"]),
                "rev": newest["rev"] if newest else 0,
                "title": newest["title"] if newest else "",
                "text": newest["text"] if newest else "",
                "saved_title": saved["title"] if saved else "",
                "saved_text": saved["text"] if saved else ""}

    def save(self, entry_id, title, text, base, written_at, final=False):
        """Store a title and text that were based on revision `base`.

        written_at is only used the first time, when the entry is created.
        final is True for the Save button and False for a draft autosave.
        Returns (saved, rev, title, text) where the last three describe the
        current state. saved is False if the entry had changed since `base`;
        both texts are kept.
        """
        now = datetime.now()
        stamp = now.isoformat(timespec="seconds")
        with self._db() as db:
            newest = self._newest(db, entry_id)
            rev = newest["rev"] if newest else 0
            old_title, old_text = (newest["title"], newest["text"]) if newest else ("", "")

            # Already stored, for example a retry after the first reply got lost.
            if (title, text) == (old_title, old_text):
                if final and newest and not newest["is_saved"]:
                    db.execute("UPDATE versions SET is_saved = 1, saved_at = ? WHERE id = ?",
                               (stamp, newest["id"]))
                    self._changed(db, entry_id)
                return True, rev, title, text

            # An entry missing here (say, after restoring a backup) is simply created.
            if newest and base != rev:
                kept = db.execute("SELECT 1 FROM versions WHERE entry_id = ? AND title = ?"
                                  " AND text = ?", (entry_id, title, text)).fetchone()
                if not kept:
                    self._insert(db, entry_id, rev, title, text, stamp, is_conflict=1, is_saved=0)
                return False, rev, old_title, old_text

            db.execute("INSERT OR IGNORE INTO entries (id, written_at) VALUES (?, ?)",
                       (entry_id, written_at))
            # Still being written in another window, so it does not belong in Trash.
            db.execute("UPDATE entries SET trashed_at = NULL WHERE id = ?", (entry_id,))
            # A text you pressed Save on is never changed, only followed by a new one.
            if (newest and not newest["is_saved"]
                    and now - datetime.fromisoformat(newest["started_at"]) < GROUP_FOR
                    and only_adds(old_title, title) and only_adds(old_text, text)):
                db.execute("UPDATE versions SET rev = ?, title = ?, text = ?, saved_at = ?,"
                           " is_saved = ? WHERE id = ?",
                           (rev + 1, title, text, stamp, int(final), newest["id"]))
            else:
                self._insert(db, entry_id, rev + 1, title, text, stamp, 0, int(final))
            self._changed(db, entry_id)
            return True, rev + 1, title, text

    def _insert(self, db, entry_id, rev, title, text, stamp, is_conflict, is_saved):
        db.execute("INSERT INTO versions (entry_id, rev, title, text, started_at, saved_at,"
                   " is_conflict, is_saved) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (entry_id, rev, title, text, stamp, stamp, is_conflict, is_saved))

    def entries(self, trash=False):
        """All entries, newest first: the normal ones, or the ones in Trash."""
        # Versions come oldest first, so later ones replace earlier ones below.
        newest, saved = {}, {}
        with self._db() as db:
            rows = db.execute("SELECT * FROM entries WHERE (trashed_at IS NOT NULL) = ?"
                              " ORDER BY written_at DESC, id", (trash,)).fetchall()
            for v in db.execute("SELECT * FROM versions WHERE is_conflict = 0 ORDER BY id"):
                newest[v["entry_id"]] = v["title"], v["text"]
                if v["is_saved"]:
                    saved[v["entry_id"]] = v["title"], v["text"]
        result = []
        for row in rows:
            draft, official = newest[row["id"]], saved.get(row["id"], ("", ""))
            title, text = draft if any(draft) else official
            result.append({"id": row["id"], "written_at": row["written_at"], "title": title,
                           "text": text, "is_draft": draft != official})
        return result

    def set_trash(self, entry_ids, trash):
        """Move entries to Trash or back. Their versions are not touched."""
        stamp = datetime.now().isoformat(timespec="seconds") if trash else None
        with self._db() as db:
            for entry_id in entry_ids:
                if db.execute("UPDATE entries SET trashed_at = ? WHERE id = ?", (stamp, entry_id)).rowcount:
                    self._changed(db, entry_id)

    def erase(self, entry_ids):
        """Erase entries for good, but only ones in Trash.

        Returns (erased texts, all remaining texts), old versions included.
        """
        erased = []
        with self._db() as db:
            for entry_id in entry_ids:
                if db.execute("SELECT 1 FROM entries WHERE id = ? AND trashed_at IS NOT NULL",
                              (entry_id,)).fetchone():
                    erased += [v["text"] for v in db.execute(
                        "SELECT text FROM versions WHERE entry_id = ?", (entry_id,))]
                    db.execute("DELETE FROM versions WHERE entry_id = ?", (entry_id,))
                    db.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
                    self._changed(db, entry_id)
            remaining = [v["text"] for v in db.execute("SELECT text FROM versions")]
        return erased, remaining

    def versions(self, entry_id=None):
        """Every stored version, newest first, for one entry or for all."""
        with self._db() as db:
            return db.execute("SELECT versions.*, written_at, trashed_at FROM versions"
                              " JOIN entries ON entries.id = entry_id"
                              " WHERE ? IS NULL OR entry_id = ? ORDER BY written_at DESC,"
                              " versions.id DESC", (entry_id, entry_id)).fetchall()
