"""Resumable book proofreading. Network calls never hold a database transaction."""

import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import chain
from pathlib import Path

import story_ai
from library import text
from scan_tools import Page
from story_book import CHOICE, HEADER, LINK
from story_review import review_pages


@dataclass(frozen=True)
class Job:
    number: int
    source: Page
    body: str
    fingerprint: str


@dataclass(frozen=True)
class Result:
    job: Job
    suggestion: str
    notes: tuple
    model: str = story_ai.MODEL


def job_for(number, path, sheet, body):
    source = Page(Path(path), sheet)
    try:
        stat = source.path.stat()
    except OSError:
        return None
    if not source.path.is_file():
        return None
    data = json.dumps([number, path, sheet, stat.st_size, stat.st_mtime_ns, body])
    return Job(number, source, body, hashlib.sha256(data.encode()).hexdigest())


ELIGIBLE = """SELECT page,source,sheet,body FROM pages
              WHERE checked=0 AND body=original
              AND NOT EXISTS (SELECT 1 FROM page_marks m WHERE m.page=pages.page)"""


def plan(book):
    """Never include manual edits, highlight ranges, missing scans or blank pages."""
    pending, results = [], []
    with book.connect() as db:
        cache = {n: (stamp, value, notes, model) for n, stamp, value, notes, model in db.execute(
            "SELECT page,fingerprint,suggestion,notes,model FROM ai_reviews")}
        pages = dict(db.execute("SELECT page,body FROM pages"))
        for number, path, sheet, body in db.execute(ELIGIBLE + " ORDER BY page"):
            if not body.strip() or not path:
                continue
            job = job_for(number, path, sheet, body)
            if not job:
                continue
            row = cache.get(number)
            if row and row[0] == job.fingerprint:
                results.append(Result(job, row[1], tuple(json.loads(row[2])), row[3]))
            else:
                pending.append(job)
    # A corrected heading can collide with another page. Flag both suggestions
    # before the bulk save, so that one conflict need not block the whole book.
    owners = {}
    for number, body in chain(pages.items(), ((r.job.number, r.suggestion) for r in results)):
        for key in headings(body):
            owners.setdefault(key, set()).add(number)
    for i, item in enumerate(results):
        duplicates = sorted(key for key in headings(item.suggestion) if len(owners[key]) > 1)
        if duplicates:
            warning = text("Másik oldalon is szereplő részcím: ", "Section also on another page: ")
            results[i] = replace(item, notes=(*item.notes, warning + ", ".join(duplicates)))
    return pending, results, len(pages) - len(pending) - len(results)


def check_current(db, job):
    row = db.execute(ELIGIBLE + " AND page=?", (job.number,)).fetchone()
    if not row or job_for(*row) != job:
        raise ValueError(text("A(z) {}. oldal vagy a forrása megváltozott. Frissítsd a listát.",
                              "Page {} or its scan changed. Refresh the list.").format(job.number))


def run(book, jobs, cancelled, progress, *, model=story_ai.MODEL):
    """Commit each response before checking for a stop. Never retry a paid call."""
    for index, job in enumerate(jobs):
        if cancelled():
            return
        with book.connect() as db:
            check_current(db, job)
            if db.execute("SELECT 1 FROM ai_reviews WHERE page=? AND fingerprint=?",
                          (job.number, job.fingerprint)).fetchone():
                continue
        progress(index, job.number)
        scan = job.source.read(1950)
        if cancelled():
            return
        suggestion, notes = story_ai.proofread(scan, (job.number, job.body), cancelled, model=model)
        if suggestion is None:
            return
        with book.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            check_current(db, job)
            db.execute("INSERT OR REPLACE INTO ai_reviews(page,fingerprint,suggestion,notes,model) VALUES(?,?,?,?,?)",
                       (job.number, job.fingerprint, suggestion, json.dumps(notes), model))
        progress(index + 1, None)


def headings(body):
    return {m[1] for s in body.splitlines() if (m := HEADER.fullmatch(s.strip())) and m[1] != "?"}


def needs_review(result):
    """Route risky proposals to the editor even if the model reported no uncertainty."""
    before, after = result.job.body, result.suggestion
    if result.notes or len(after.strip()) < .8 * len(before.strip()):
        return True
    if not headings(before).issubset(headings(after)):
        return True
    for pattern in (CHOICE, LINK):
        old = Counter(m[1] for m in pattern.finditer(before))
        if old - Counter(m[1] for m in pattern.finditer(after)):
            return True
    return bool(review_pages({result.job.number: after})[0])


def apply(book, results):
    """Publish selected clean results atomically, with a consistent pre-change snapshot."""
    if not results or any(needs_review(item) or item.suggestion == item.job.body for item in results):
        raise ValueError(text("Csak ellenőrzési jelzés nélküli javítások menthetők együtt.",
                              "Only changes without review flags can be saved together."))
    with book.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        for item in results:
            check_current(db, item.job)
            saved = db.execute("SELECT fingerprint,suggestion,notes,model FROM ai_reviews WHERE page=?",
                               (item.job.number,)).fetchone()
            if not saved or saved != (item.job.fingerprint, item.suggestion, "[]", item.model):
                raise ValueError(text("A javaslatok megváltoztak. Nyisd meg újra a listát.",
                                      "The suggestions changed. Reopen the list."))
        folder = book.path.parent / "backups"
        folder.mkdir(exist_ok=True)
        backup = folder / f"before-ai-{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite3"
        # The writer reservation excludes concurrent changes; read via a separate connection.
        with closing(sqlite3.connect(book.path.resolve().as_uri() + "?mode=ro", uri=True)) as source, \
                closing(sqlite3.connect(backup)) as dest:
            source.backup(dest)
            if dest.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError(text("A biztonsági mentés sérült.", "Backup integrity check failed."))
        db.executemany("UPDATE pages SET body=?, checked=0 WHERE page=?",
                       [(item.suggestion, item.job.number) for item in results])
        db.executemany("DELETE FROM ai_reviews WHERE page=?", [(item.job.number,) for item in results])
        book.rebuild(db)
    return backup
