"""Local editable transcript and derived index. Printed identifiers are strings, not decimals."""

import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from library import text
from story_icons import AUTHORS, SUMMARY

NUMBER = r"[A-Z]?\d{1,4}(?:\.\d{1,3})?"
HEADER = re.compile(rf"^#\s*({NUMBER}|\?)(?:\s+\[({'|'.join(AUTHORS)})\])?\s*$")
CHOICE_LETTERS = "ABCDEFGHIJKLMNO"
CHOICE = re.compile(rf"^([{CHOICE_LETTERS}])\.[ \t]+(\S.*)$", re.M)
LINK = re.compile(rf"\b(?:lapozz|folytasd)\s+(?:az?\s+)?({NUMBER})(?!\w|[.,]\s*(?:\d|[IlO]\s*-))", re.I)
# Scanned lines sometimes lose either "Térj" or "vissza a". A ship mention alone is not a command.
RETURN = re.compile(r"\b(?:térj(?:etek)?\s+(?:vissza\s+)?(?:a\s+)?|vissza\s+a\s+)hajóra\b", re.I)
TRIAL = re.compile(r"^(?:KÜZDELEM|Kudarc|KUDARC|[A-ZÁÉÍÓÖŐÚÜŰ]{3,}\s+\d+)\b", re.M)
SUCCESS = text("Sikerült", "Success")
FAILURE = text("Nem sikerült", "Failure")


def targets(body):
    return list(dict.fromkeys(m[1].upper() for m in LINK.finditer(body)))


def parts(body):
    """Keep choice consequences out of the passage spoken before a decision."""
    matches = list(CHOICE.finditer(body))
    if not matches:
        return body, []
    options = []
    for i, match in enumerate(matches):
        end = matches[i+1].start() if i+1 < len(matches) else len(body)
        title = match[0]
        rest = body[match.end():end].strip().splitlines()
        while rest and title[-1] not in ".!?:…" and not (
                TRIAL.match(rest[0]) or LINK.search(rest[0]) or RETURN.match(rest[0])):
            title += " " + rest.pop(0)
        options.append((title, "\n".join(rest)))
    return body[:matches[0].start()].strip(), options


def condition(body):
    """Stop at the first conditional instruction, never borrowing a later choice's link."""
    if not re.match(r"(?:Amennyiben|Ha)\b", body, re.I):
        return None
    link = LINK.search(body, 0, 300)
    if link:
        prefix = body[:link.start()]
        if (CHOICE.search(prefix) or TRIAL.search(prefix) or SUMMARY in prefix
                or re.search(r"[.!?]\s+|\b(?:amennyiben|ha)\b", prefix[1:], re.I)):
            return None
        tail = re.match(r"\s*-\w+[.,]?", body[link.end():])
        end = link.end() + (tail.end() if tail else 0)
        return body[:end], body[end:].lstrip(". \n")


def trial_break(body):
    """Do not expose the next recap before the table resolves the encounter."""
    trial = TRIAL.search(body)
    if trial and (trial[0].startswith("KÜZDELEM") or
                  (not trial[0].lower().startswith("kudarc") and SUMMARY in body[trial.end():])):
        end = body.find("\n", trial.end())
        if end > 0 and body[end:].strip():
            return body[:end], body[end:].strip()
    return None


def spoken(body):
    lines = []
    for line in body.splitlines():
        if line.startswith(SUMMARY):
            continue
        if TRIAL.match(line) or line.lower().startswith("kudarc"):
            break
        link = LINK.search(line)
        if link:
            # OCR can join a complete sentence and the following page instruction.
            before = line[:link.start()].rstrip(" (")
            if before.endswith((".", "!", "?", "…")):
                lines.append(before)
            break
        lines.append(line)
    # The speech engine needs line starts to distinguish dialogue from punctuation.
    return "\n".join(lines).strip()


def spoken_rule(rule):
    """Read a section ID as a reference rather than a decimal, date or sentence break."""
    def reference(match):
        number = match[1]
        if number[:1].isalpha():
            number = number[0] + " " + number[1:]
        return match[0][:match.start(1)-match.start()] + number.replace(".", " pont ")

    return LINK.sub(reference, " ".join(rule.split()))


def summary(body):
    return " ".join(line[len(SUMMARY):] for line in body.splitlines() if line.startswith(SUMMARY))


def shared_penalty(body):
    """A numeric failure cost can precede a common continuation, without a separate jump."""
    match = re.match(r"(?i)^Kudarc:\s*[-−–]\s*\d+\s+[\w-]+\.(?:[ \t]*\([^()]*\))?(?=\n|$)", body)
    if match and not targets(match[0]) and "módban" not in body.lower():
        return match[0], body[match.end():].strip()


@dataclass(frozen=True)
class ModeBranches:
    normal: str
    brutal: str
    success: str | None
    normal_rule: str
    brutal_rule: str


def failure_modes(body):
    """Read each mode in isolation. A normal-mode jump is not proof of a success link."""
    failure = re.search(r"(?im)^Kudarc\s*:\s*", body)
    if not failure:
        return None
    rule = body[failure.end():]
    end = re.search(r"(?i)\(\s*lapozz\b", rule)
    success = targets(rule[end.start():]) if end else []
    rule = rule[:end.start()] if end else rule
    modes = list(re.finditer(r"(?i)\b(?:(?:ha|amennyiben)\s+)?(normál|brutális)\s+módban\b", rule))
    if len(modes) != 2 or modes[0][1].lower() == modes[1][1].lower():
        return None
    clauses = {modes[0][1].lower(): rule[:modes[1].start()].strip(),
               modes[1][1].lower(): rule[modes[1].start():].strip()}
    normal, brutal = clauses["normál"], clauses["brutális"]
    normal_targets, brutal_targets = targets(normal), targets(brutal)
    if len(normal_targets) == len(brutal_targets) == 1:
        return ModeBranches(normal_targets[0], brutal_targets[0], success[0] if len(success) == 1 else None,
                            normal, brutal)


def branch_ranges(body):
    """Return character spans for the same sections, options and failure clauses the reader sees."""
    starts = list(re.finditer(r"(?m)^#.*$", body))
    boundaries = [0] + [m.start() for m in starts if m.start()] + [len(body)]
    for start, stop in zip(boundaries, boundaries[1:]):
        section = body[start:stop]
        heading = HEADER.fullmatch(section.split("\n", 1)[0])
        key = heading[1] if heading else "?"
        choices = list(CHOICE.finditer(section))
        for i, match in enumerate(choices):
            first = start + match.start()
            last = start + choices[i+1].start() if i+1 < len(choices) else stop
            block = body[first:last].rstrip()
            detail = parts(block)[1][0][1]
            # A title can run across several OCR lines. Do not treat the second
            # line of the question as a cost, a test or another choice.
            split = first + (block.rfind(detail) if detail else len(block))
            yield key, match[1], first, split, first + len(block), detail


def routes(body):
    """Keep exceptional multi-mode instructions manual; never guess an outcome."""
    links = targets(body)
    fail = re.search(r"\bkudarc\s*:", body, re.I)
    if fail and "módban" not in body.lower() and not targets(body[:fail.start()]):
        if len(links) == 2:
            failed, success = links
            return [(SUCCESS, success), (FAILURE, failed)]
        penalty = shared_penalty(body[fail.start():])
        if len(links) == 1 and penalty and LINK.match(penalty[1].lstrip("(")):
            return [(SUCCESS, links[0]), (FAILURE, links[0])]
    return [(text("Folytatás", "Continue"), key) for key in links]


def index_pages(rows, credits):
    """Join continuations only across consecutive pages. Unknown headings are hard stops."""
    sections = {}
    current = previous = None
    for page, body, checked in rows:
        if previous != page - 1:
            current = None
        previous = page
        for raw in body.splitlines():
            line = raw.strip()
            if line.startswith("#"):
                match = HEADER.fullmatch(line)
                if not match:
                    raise ValueError(text("Hibás cím a(z) {}. oldalon: {}", "Invalid heading on page {}: {}")
                                     .format(page, line[:40]))
                current = match[1]
                if current == "?":
                    current = None
                    continue
                if current in sections:
                    raise ValueError(text("Ismétlődő rész: {} ({}. és {}. oldal).",
                                          "Duplicate section: {} (pages {} and {}).")
                                     .format(current, sections[current][0], page))
                if match[2]:
                    credits[current] = match[2]
                sections[current] = [page, [], checked]
            elif current and line:
                section = sections[current]
                section[1].append(line)
                section[2] &= checked
    return [(key, page, "\n".join(lines), checked) for key, (page, lines, checked) in sections.items()]


class Book:
    def __init__(self, folder):
        self.path = Path(folder) / "stories.sqlite3"

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS pages (
                    page INTEGER PRIMARY KEY, source TEXT, sheet INTEGER, original TEXT,
                    body TEXT, checked INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS page_marks (
                    page INTEGER, color TEXT, first TEXT, last TEXT,
                    PRIMARY KEY(page, color, first));
                CREATE TABLE IF NOT EXISTS ai_reviews (
                    page INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL,
                    suggestion TEXT NOT NULL, notes TEXT NOT NULL, model TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS stories (
                    id TEXT PRIMARY KEY, page INTEGER, body TEXT, checked INTEGER);
                CREATE TABLE IF NOT EXISTS links (story TEXT, target TEXT);
                CREATE TABLE IF NOT EXISTS credits (story TEXT PRIMARY KEY, author TEXT);
                CREATE TABLE IF NOT EXISTS locations (
                    map TEXT, id TEXT, x REAL, y REAL, PRIMARY KEY(map,id));
                CREATE TABLE IF NOT EXISTS campaigns (
                    id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, revision INTEGER NOT NULL,
                    updated TEXT NOT NULL, snapshot TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS campaign_log (
                    campaign INTEGER NOT NULL, revision INTEGER NOT NULL, stamp TEXT NOT NULL,
                    section TEXT, entry TEXT NOT NULL, PRIMARY KEY(campaign, revision));
            """)
            # Before model selection every cached proposal came from GPT-4.1 mini.
            if not any(row[1] == "model" for row in db.execute("PRAGMA table_info(ai_reviews)")):
                db.execute("ALTER TABLE ai_reviews ADD COLUMN model TEXT NOT NULL DEFAULT 'gpt-4.1-mini'")
            yield db

    @staticmethod
    def rebuild(db):
        credits = {}
        sections = index_pages(db.execute("SELECT page,body,checked FROM pages ORDER BY page"), credits)
        db.execute("DELETE FROM stories")
        db.execute("DELETE FROM links")
        db.execute("DELETE FROM credits")
        db.executemany("INSERT INTO credits VALUES(?,?)", credits.items())
        db.executemany("INSERT INTO stories VALUES(?,?,?,?)", sections)
        db.executemany("INSERT INTO links VALUES(?,?)",
                       ((key, target) for key, _, body, _ in sections for target in targets(body)))

    def add(self, first, pages, transcripts, *, replace=False):
        if first < 1 or len(pages) != len(transcripts) or not pages:
            raise ValueError(text("Hibás oldalszám.", "Invalid page range."))
        with self.connect() as db:
            if replace and len(pages) == 1:
                db.execute("DELETE FROM ai_reviews WHERE page=?", (first,))
                db.execute("DELETE FROM page_marks WHERE page=?", (first,))
                db.execute("DELETE FROM pages WHERE page=?", (first,))
            for number, (page, body) in enumerate(zip(pages, transcripts), first):
                try:
                    db.execute("INSERT INTO pages VALUES(?,?,?,?,?,0)",
                               (number, str(page.path.resolve()), page.number, body, body))
                except sqlite3.IntegrityError as exc:
                    raise ValueError(text("A(z) {}. oldal már megvan. Nem írtuk felül.",
                                          "Page {} already exists. Nothing overwritten.").format(number)) from exc
            self.rebuild(db)

    def delete_pages(self, numbers):
        """Remove only the selected transcripts and marks, preserving printed page numbers."""
        rows = [(n,) for n in set(numbers)]
        if not rows:
            return
        if any(type(n) is not int or n < 1 for n, in rows):
            raise ValueError(text("Hibás oldalszám.", "Invalid page number."))
        with self.connect() as db:
            deleted = db.executemany("DELETE FROM pages WHERE page=?", rows)
            if deleted.rowcount != len(rows):
                raise ValueError(text("Az oldallista megváltozott. Nyisd meg újra a kötetet.",
                                      "The page list changed. Reopen the book."))
            db.executemany("DELETE FROM page_marks WHERE page=?", rows)
            db.executemany("DELETE FROM ai_reviews WHERE page=?", rows)
            self.rebuild(db)

    def marks(self, page):
        """Private editor annotations, kept out of the transcript and the narration index."""
        with self.connect() as db:
            return tuple(db.execute("SELECT color,first,last FROM page_marks WHERE page=? ORDER BY color,first",
                                    (page,)))

    def edit(self, page, body, checked, *, source=None, marks=None):
        if checked and any(re.match(r"^\s*#\s*\?", line) for line in body.splitlines()):
            raise ValueError(text("Előbb javítsd a # ? jelöléseket.", "Resolve # ? headings first."))
        with self.connect() as db:
            if source is not None:
                # Relinking a scan must not replace the original OCR or any manual corrections.
                db.execute("UPDATE pages SET source=?, sheet=? WHERE page=?",
                           (str(source.path.resolve()), source.number, page))
            if marks is not None:
                db.execute("DELETE FROM page_marks WHERE page=?", (page,))
                db.executemany("INSERT INTO page_marks VALUES(?,?,?,?)", ((page, *mark) for mark in marks))
            else:
                # External edits without updated ranges must not colour unrelated text.
                db.execute("DELETE FROM page_marks WHERE page=? AND EXISTS "
                           "(SELECT 1 FROM pages WHERE page=? AND body<>?)", (page, page, body))
            if source is not None or checked or marks:
                db.execute("DELETE FROM ai_reviews WHERE page=?", (page,))
            else:
                db.execute("DELETE FROM ai_reviews WHERE page=? AND EXISTS "
                           "(SELECT 1 FROM pages WHERE page=? AND body<>?)", (page, page, body))
            db.execute("UPDATE pages SET body=?, checked=? WHERE page=?", (body, checked, page))
            self.rebuild(db)

    def pages(self):
        if not self.path.exists():
            return []
        with self.connect() as db:
            return [row[0] for row in db.execute("SELECT page FROM pages ORDER BY page")]

    def page(self, number):
        with self.connect() as db:
            return db.execute("SELECT source,sheet,body,checked FROM pages WHERE page=?", (number,)).fetchone()

    def transcripts(self):
        if not self.path.exists():
            return {}
        with self.connect() as db:
            return dict(db.execute("SELECT page,body FROM pages"))

    def other_sections(self, page):
        """The editor supplies the current page's section IDs from its unsaved draft."""
        with self.connect() as db:
            return {row[0] for row in db.execute("SELECT id FROM stories WHERE page<>?", (page,))}

    def report(self, page):
        with self.connect() as db:
            total = db.execute("SELECT count(*) FROM stories").fetchone()[0]
            missing = [row[0] for row in db.execute("""
                SELECT DISTINCT target FROM links JOIN stories ON story=id
                WHERE page=? AND target NOT IN (SELECT id FROM stories)
            """, (page,))]
            return total, missing

    def story(self, key):
        if self.path.exists():
            with self.connect() as db:
                return db.execute("SELECT page,body,checked FROM stories WHERE id=?", (key,)).fetchone()

    def author(self, key):
        if self.path.exists():
            with self.connect() as db:
                row = db.execute("SELECT author FROM credits WHERE story IN (?,?) ORDER BY story=? DESC LIMIT 1",
                                 (key, key.partition(".")[0], key)).fetchone()
                if row:
                    return AUTHORS.get(row[0])
        return None

    def pin(self, path, key, x, y):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO locations VALUES(?,?,?,?)", (str(path), key, x, y))

    def locate(self, key):
        if not self.path.exists():
            return []
        with self.connect() as db:
            return db.execute("SELECT map,x,y FROM locations WHERE id=?", (key,)).fetchall()

    def pins(self, path):
        if not self.path.exists():
            return []
        with self.connect() as db:
            return db.execute("SELECT id,x,y FROM locations WHERE map=? AND id IN (SELECT id FROM stories)",
                              (str(path),)).fetchall()
