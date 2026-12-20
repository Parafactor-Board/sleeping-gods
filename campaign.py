"""Optional campaign saves. The journal travels with the book, not with the plugin."""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zlib import crc32

from library import text
from story_book import Book


def names(book):
    if not book.path.exists():
        return []
    with book.connect() as db:
        return [row[0] for row in db.execute("SELECT name FROM campaigns ORDER BY updated DESC, id DESC")]


def snapshot(atlas, keywords, *, fresh=False):
    """Use sheet names, not absolute paths or list indices that change when a page is inserted."""
    reader = atlas.narrator
    ship = atlas.ship
    return {
        "mode": reader.mode,
        "map": Path(atlas.pages[atlas.index]).name if atlas.pages else None,
        "turns": atlas.turns,
        "ship": [Path(atlas.pages[ship[0]]).name, *ship[1:]] if ship and not fresh else None,
        "trail": [] if fresh or not reader.state else [*reader.history[-64:], reader.state],
        "keywords": [] if fresh else list(keywords),
    }


def bookmarks(db, trail):
    """Save ranges in the indexed book, not up to 65 copies of entire passages."""
    result = []
    for key, passage, title in trail:
        if key is None:
            result.append(None)
            continue
        row = db.execute("SELECT body FROM stories WHERE id=?", (key,)).fetchone()
        start = row[0].find(passage) if row and row[0] else -1
        if start < 0:
            raise ValueError(text("Megváltozott a kötet. Nyisd meg újra a részt.",
                                  "The book changed. Reopen the section."))
        result.append((key, start, len(passage), title, crc32(row[0].encode())))
    return result


@dataclass
class Campaign:
    book: Book
    name: str
    id: int | None = None
    revision: int = 0
    updated: str = ""

    def save(self, state, entry=None):
        stamp = datetime.now().isoformat(timespec="microseconds")
        revision = self.revision + 1
        with self.book.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            data = dict(state, trail=bookmarks(db, state["trail"]))
            payload = json.dumps(data, ensure_ascii=False, allow_nan=False)
            if self.id is None:
                self.name = self.name.strip()
                if not 1 <= len(self.name) <= 48:
                    raise ValueError(text("A név 1–48 karakter legyen.", "Use a name of 1–48 characters."))
                if any(name.casefold() == self.name.casefold() for name, in db.execute("SELECT name FROM campaigns")):
                    raise ValueError(text("Már van ilyen nevű kampány.", "This campaign name is taken."))
                number = db.execute("INSERT INTO campaigns(name,revision,updated,snapshot) VALUES(?,?,?,?)",
                                    (self.name, revision, stamp, payload)).lastrowid
            else:
                number = self.id
                changed = db.execute("UPDATE campaigns SET revision=?,updated=?,snapshot=? WHERE id=? AND revision=?",
                                     (revision, stamp, payload, number, self.revision))
                if not changed.rowcount:
                    raise ValueError(text("A kampány máshol megváltozott. Nyisd meg újra.",
                                          "The campaign changed elsewhere. Reopen it."))
            if entry:
                section = state["trail"][-1][0] if state["trail"] else None
                db.execute("INSERT INTO campaign_log VALUES(?,?,?,?,?)", (number, revision, stamp, section, entry))
        self.id, self.revision, self.updated = number, revision, stamp

    def entries(self):
        with self.book.connect() as db:
            return db.execute("SELECT stamp,section,entry FROM campaign_log WHERE campaign=? ORDER BY revision DESC",
                              (self.id,)).fetchall()

    @classmethod
    def load(cls, book, name, pages):
        """Validate before switching. Never resume stale text after a book correction."""
        warnings = []
        sheets = [Path(path).name for path in pages]

        def sheet(filename):
            if filename is None:
                return None
            if sheets.count(filename) != 1:
                warnings.append(text("Nem azonosítható térkép: ", "Cannot match map: ") + str(filename))
                return None
            return sheets.index(filename)

        invalid = text("Hibás kampánymentés.", "Invalid campaign save.")
        with book.connect() as db:
            row = db.execute("SELECT id,revision,updated,snapshot FROM campaigns WHERE name=?", (name,)).fetchone()
            if not row:
                raise ValueError(text("A kampány nem található.", "Campaign not found."))
            campaign = cls(book, name, *row[:3])
            state = json.loads(row[3])
            if (not isinstance(state, dict) or state.get("mode") not in ("normal", "brutal")
                    or type(state.get("turns")) is not int or state["turns"] not in range(4)
                    or not isinstance(state.get("keywords"), list)
                    or not all(isinstance(k, str) for k in state["keywords"])
                    or not isinstance(state.get("trail"), list) or len(state["trail"]) > 65):
                raise ValueError(invalid)
            state["index"] = sheet(state.get("map"))
            ship = state.setdefault("ship", None)
            if ship is not None:
                if (not isinstance(ship, list) or len(ship) != 3
                        or not all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in ship[1:])):
                    raise ValueError(invalid)
                index = sheet(ship[0])
                state["ship"] = None if index is None else [index, *ship[1:]]
            trail = []
            for point in state["trail"]:
                if point is None:
                    trail.append((None, "", ""))
                    continue
                if not isinstance(point, list) or len(point) != 5:
                    raise ValueError(invalid)
                key, start, length, title, checksum = point
                if (not isinstance(key, str) or not isinstance(title, str)
                        or not all(type(v) is int and v >= 0 for v in (start, length, checksum))):
                    raise ValueError(invalid)
                story = db.execute("SELECT body FROM stories WHERE id=?", (key,)).fetchone()
                if not story or not story[0]:
                    warnings.append(text("Hiányzó rész: ", "Missing section: ") + key)
                    if point is state["trail"][-1]:
                        trail.clear()
                elif crc32(story[0].encode()) != checksum or start + length > len(story[0]):
                    warnings.append(text("Módosult rész, az elejéről indul: ", "Changed section, restarting: ") + key)
                    trail.append((key, story[0], ""))
                else:
                    trail.append((key, story[0][start:start + length], title))
            state["trail"] = trail
        return campaign, state, list(dict.fromkeys(warnings))
