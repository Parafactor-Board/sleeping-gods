import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import story_ai
import story_batch as batch
from scan_tools import Page
from story_book import Book


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.book = Book(self.root)
        self.image = self.root / "scan.png"
        Image.new("RGB", (100, 150), "white").save(self.image)
        self.pages = [Page(self.image)] * 3
        self.book.add(1, self.pages, ["# 1\nEgy", "# 2\nKettő", "# ?\nHárom"])
        self.stop = threading.Event()

    def run_pages(self, jobs, answer):
        with patch("story_ai.proofread", side_effect=answer) as api:
            batch.run(self.book, jobs, self.stop.is_set, Mock())
        return api

    def test_only_eligible_pages_are_priced_or_sent(self):
        self.book.add(4, [Page(self.image), Page(self.root / "missing.png")], ["\n", "# 5\nÖt"])
        self.book.edit(1, "Mentett javítás", False)
        self.book.edit(2, "# 2\nKettő", True)
        self.book.edit(3, "# ?\nHárom", False, marks=[("blue", "2.0", "2.2")])
        self.assertEqual(batch.plan(self.book), ([], [], 5))
        self.assertEqual(story_ai.estimate_usd([]), (0, 0))
        low, high = story_ai.estimate_usd(["szöveg"] * 5)
        self.assertGreater(low, 0)
        self.assertGreater(high, low)
        self.assertGreater(story_ai.estimate_usd(["szöveg"] * 6)[0], low)

    def test_legacy_suggestions_survive_model_switch_and_only_pending_pages_are_sent(self):
        jobs, _, _ = batch.plan(self.book)
        with self.book.connect() as db:
            db.execute("DROP TABLE ai_reviews")
            db.execute("CREATE TABLE ai_reviews(page INTEGER PRIMARY KEY,fingerprint TEXT,suggestion TEXT,notes TEXT)")
            db.execute("INSERT INTO ai_reviews VALUES(1,?,?,?)", (jobs[0].fingerprint, "# 1\nElső", "[]"))
        remaining, ready, _ = batch.plan(self.book)
        self.assertEqual(ready[0].model, "gpt-4.1-mini")
        self.assertEqual([j.number for j in remaining], [2, 3])
        with patch("story_ai.proofread", side_effect=[("# 2\nMásodik", []), ("# 3\nHarmadik", [])]) as api:
            batch.run(self.book, jobs, self.stop.is_set, Mock(), model="gpt-5.4")
            self.assertEqual([c.kwargs["model"] for c in api.call_args_list], ["gpt-5.4"] * 2)
        self.assertEqual([r.model for r in batch.plan(self.book)[1]], ["gpt-4.1-mini", "gpt-5.4", "gpt-5.4"])

    def test_cancel_during_request_keeps_result_and_resume_skips_it(self):
        jobs, _, _ = batch.plan(self.book)

        def stop_after_upload(scan, selection, cancelled, *, model):
            self.stop.set()
            return "# 1\nElső", []

        self.run_pages(jobs, stop_after_upload).assert_called_once()
        self.assertEqual(self.book.page(1)[2], "# 1\nEgy")
        remaining, ready, skipped = batch.plan(Book(self.root))
        self.assertEqual([j.number for j in remaining], [2, 3])
        self.assertEqual([r.job.number for r in ready], [1])
        self.assertEqual(skipped, 0)
        self.stop.clear()
        api = self.run_pages(jobs, [("# 2\nKettő", []), ("# 3\nHárom", ["Ellenőrizd"])])
        self.assertEqual([call.args[1][0] for call in api.call_args_list], [2, 3])
        self.assertEqual(batch.plan(self.book)[0], [])
        self.book.delete_pages([1])
        self.book.add(1, self.pages[:1], ["# 1\nEgy"])
        self.assertEqual([j.number for j in batch.plan(self.book)[0]], [1])

    def test_network_error_stops_without_losing_previous_pages(self):
        jobs = batch.plan(self.book)[0]
        with self.assertRaisesRegex(RuntimeError, "offline"):
            self.run_pages(jobs, [("# 1\nElső", []), RuntimeError("offline")])
        self.assertEqual([j.number for j in batch.plan(self.book)[0]], [2, 3])
        self.assertEqual(self.book.story("1")[1], "Egy")

    def test_stale_plans_and_edits_during_upload(self):
        jobs = batch.plan(self.book)[0]
        self.book.edit(1, "Kézi", False)
        with patch("story_ai.proofread") as api, self.assertRaises(ValueError):
            batch.run(self.book, jobs, self.stop.is_set, Mock())
        api.assert_not_called()

        def edit(scan, selection, cancelled, *, model):
            self.book.edit(2, "Módosult", False)
            return "# 2\nJavaslat", []

        with self.assertRaises(ValueError):
            self.run_pages(jobs[1:], edit)
        self.assertEqual(batch.plan(self.book)[1], [])
        self.assertEqual(self.book.page(2)[2], "Módosult")

    def test_publish_backs_up_first_and_rebuilds_without_verifying(self):
        self.book.pin("map", "1", .2, .4)
        self.run_pages(batch.plan(self.book)[0], [
            ("# 1\nLapozz a 3-hoz.", []), ("# 2\nMásodik", ["Szám?"]), ("# 3\nHárom", [])])
        _, ready, _ = batch.plan(self.book)
        with self.assertRaises(ValueError):
            batch.apply(self.book, ready)
        backup = batch.apply(self.book, [ready[0], ready[2]])
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute("SELECT body FROM pages WHERE page=1").fetchone()[0], "# 1\nEgy")
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        self.assertEqual(self.book.report(1), (3, []))
        self.assertEqual(self.book.story("3"), (3, "Három", 0))
        self.assertEqual(self.book.locate("1"), [("map", .2, .4)])
        self.assertEqual(self.book.page(2)[2], "# 2\nKettő")
        self.assertEqual(batch.plan(self.book), ([], [ready[1]], 2))

    def test_failed_rebuild_rolls_back_and_edited_page_is_not_replaced(self):
        self.run_pages(batch.plan(self.book)[0][:2], [("# 1\nElső", []), ("# 2\nMásodik", [])])
        ready = batch.plan(self.book)[1]
        with patch.object(self.book, "rebuild", side_effect=ValueError("conflict")), self.assertRaises(ValueError):
            batch.apply(self.book, ready)
        self.assertEqual(self.book.page(1)[2], "# 1\nEgy")
        self.assertEqual(batch.plan(self.book)[1], ready)
        self.book.edit(2, "# 2\nMegőrzendő", False)
        with self.assertRaises(ValueError):
            batch.apply(self.book, ready)
        self.assertEqual(self.book.page(2)[2], "# 2\nMegőrzendő")
        self.assertEqual(self.book.page(1)[2], "# 1\nEgy")

    def test_uncertainty_missing_headings_short_or_truncated_responses_require_review(self):
        first = batch.plan(self.book)[0][0]
        for value in ("# 1\nEgy\n# ?", "# 1\nEgy\nLapozz", "# 1", "# 5\nMásik"):
            self.assertTrue(batch.needs_review(batch.Result(first, value, ())))

    def test_conflicting_proposals_and_lost_choices_are_excluded_from_bulk_save(self):
        self.book.add(4, self.pages[:1], ["# 4\nO. Indulj.\nLapozz a 2-höz."])
        answers = [("# 1\nElső", []), ("# 2\nMásodik", []), ("# 1\nÜtközés", []),
                   ("# 4\nIndulj tovább.\nLapozz a 2-höz.", [])]
        self.run_pages(batch.plan(self.book)[0], answers)
        self.book.edit(2, "# 2\nKettő", False)
        jobs, results, _ = batch.plan(self.book)
        self.assertEqual(jobs, [])
        self.assertEqual([batch.needs_review(item) for item in results], [True, False, True, True])
        batch.apply(self.book, [results[1]])
        self.assertEqual(self.book.story("2")[1], "Második")
        self.assertIn("O. Indulj.", self.book.story("4")[1])
