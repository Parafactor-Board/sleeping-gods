import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import customtkinter as ctk
from PIL import Image

from library import text
from scan_tools import Page
from story_book import Book
from story_editor import Editor
from story_markup import blocks, format_rows, inspect_block
from story_ocr import scan_region
from story_preview import RegionReview


class RegionTests(unittest.TestCase):
    def test_identical_success_and_normal_numbers_have_separate_ranges(self):
        body = ("# 1\nKÜZDELEM: 46\nKudarc: Amennyiben brutális módban játszol, lapozz\n"
                "a H1.7-hez. Ha normál módban játszol, folytasd az 1.1-gyel.\n(Lapozz az 1.1-hez)\n"
                "A. Indulj.\nKudarc: lapozz a 4-hez.\n(Lapozz\nB. Várj.\nTérj vissza a hajóra.\n# 2\nA.  ")
        intro, a, b, ending = blocks(body)
        spans, targets = inspect_block(body, intro)
        self.assertEqual([(t.kind, body[t.first:t.end]) for t in targets],
                         [("brutal", "H1.7"), ("normal", "1.1"), ("success", "1.1")])
        self.assertGreater(targets[-1].first, targets[1].end)
        self.assertTrue(any(kind == "normal" and "normál" in body[i:j] for kind, i, j in spans))
        self.assertEqual([t.kind for t in inspect_block(body, a)[1]], ["failure", "broken"])
        self.assertEqual([t.kind for t in inspect_block(body, b)[1]], ["ship"])
        self.assertEqual(ending.section, "2")

    def test_formatting_never_joins_across_a_choice_or_heading(self):
        for value in ("Egy\n# 1", "Egy\nA. Válassz.", "Egy\nKudarc: -2 élet.", "Egy\n[könyv] Röviden.",
                      "Egy\n(Lapozz 3)", "Egy\nTérj vissza a hajóra."):
            with self.assertRaises(ValueError):
                format_rows(value, "join")
        for role in ("plain", "summary", "B"):
            with self.assertRaises(ValueError):
                format_rows("A. Egy\nB. Másik", role)
        self.assertEqual(format_rows("Első\nsor.", "summary"), "[könyv] Első\n[könyv] sor.")
        self.assertEqual(format_rows("[könyv] Első\n[könyv] sor.", "plain"), "Első\nsor.")
        self.assertEqual(format_rows("Első\nsor.", "join"), "Első sor.")
        self.assertEqual(format_rows("A. Várj.", "B"), "B. Várj.")
        self.assertEqual(format_rows("H1.3", "success"), "(Lapozz H1.3)")
        self.assertEqual(format_rows("1.3 [Laukat]", "heading"), "# 1.3 [Laukat]")
        with self.assertRaises(ValueError):
            format_rows("Tartsd meg ezt a szöveget!", "ship")

    def test_original_crop_and_reading_order(self):
        page = Mock()
        page.read.return_value = Image.new("RGB", (2000, 3000), "white")
        page.read.return_value.putpixel((1200, 750), (255, 0, 0))
        rows = [{"x": 5, "y": 50, "t": "Második"}, {"x": 30, "y": 10, "t": "Első"}]
        with patch("story_ocr.windows") as windows, patch("story_ocr.recognize", return_value=rows) as recognize:
            process = windows.return_value.__enter__.return_value
            process.poll.return_value = None
            crop, result = scan_region(page, (.6, .25, .95, .5), lambda: False)
            page.read.assert_called_once_with(3400)
            self.assertEqual(crop.size, (700, 750))
            self.assertEqual(crop.getpixel((0, 0)), (255, 0, 0))
            self.assertEqual(recognize.call_args.args[1].size, (760, 810))
            self.assertEqual(result, "Első\nMásodik")
            process.terminate.assert_called_once()

    def test_cancelled_before_read(self):
        page = Mock()
        self.assertEqual(scan_region(page, (0, 0, 1, 1), lambda: True), (None, ""))
        page.read.assert_not_called()


class PreviewTests(unittest.TestCase):
    body = "# 1\nA. Hibás sor.\n\nB. Marad.\n[könyv] Összefoglaló."

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.image = Image.new("RGB", (1000, 1500), "white")
        self.image.save(root / "page.png")
        self.book = Book(root)
        self.book.add(1, [Page(root / "page.png"), Page(root / "missing.png")], [self.body, "# 2\nVége."])
        self.app = ctk.CTk()
        self.addCleanup(self.close)
        self.editor = Editor(self.app, self.book, 1)
        self.app.update()
        self.preview = self.editor.preview
        self.entry = self.editor.editor._textbox

    def close(self):
        for job in self.app.tk.call("after", "info"):
            self.app.tk.call("after", "cancel", job)
        self.app.destroy()

    def test_highlight_is_private_persistent_and_undoable(self):
        e = self.editor
        e.goto_block(e.blocks[1].label)
        e.select_block()
        self.assertEqual(self.entry.get("sel.first", "sel.last"), "A. Hibás sor.")
        e.color_selection("mint")
        self.assertEqual(e.marks(), (("mint", "2.0", "2.13"),))
        self.assertEqual(self.book.marks(1), ())
        with patch("story_editor.messagebox.askyesnocancel", return_value=None) as prompt:
            e.jump(2)
            prompt.assert_called_once()
            self.assertEqual(e.page, 1)
        e.undo()
        self.assertFalse(e.changed())
        e.color_selection("violet")
        self.assertTrue(e.save())
        self.assertEqual(self.book.page(1)[2], self.body)
        self.assertEqual(self.book.marks(1), e.marks())
        self.assertNotIn("violet", self.book.story("1")[1])
        e.load(2)
        self.assertFalse(e.marks())
        e.load(1)
        self.assertIn("paint_violet", self.entry.tag_names("2.2"))
        self.entry.mark_set("insert", "2.2")
        e.color_selection(None)
        self.assertFalse(e.marks())
        self.assertTrue(e.save())
        self.assertFalse(self.book.marks(1))

    def test_discard_colour_and_follow_edited_headings(self):
        e = self.editor
        e.color_selection("mint")
        with patch("story_editor.messagebox.askyesnocancel", return_value=False):
            e.jump(2)
        self.assertEqual(e.page, 2)
        e.jump(1)
        self.assertFalse(e.marks())
        self.entry.insert("end", "\nLapozz 7\nLapozz 2")
        self.app.update()
        self.assertIn("check", self.entry.tag_names("6.7"))
        self.assertNotIn("check", self.entry.tag_names("7.7"))
        self.entry.insert("end", "\n# 7")
        self.app.update()
        self.assertNotIn("check", self.entry.tag_names("6.7"))
        self.assertIsNone(self.book.story("7"))

    def test_role_change_and_selecting_a_destination(self):
        e = self.editor
        self.entry.mark_set("insert", "2.2")
        e.color_selection("blue")
        e.apply_role("B")
        self.app.update()
        self.assertEqual(self.entry.get("2.0", "2.end"), "B. Hibás sor.")
        self.assertIn("paint_blue", self.entry.tag_names("2.2"))
        e.undo()
        self.app.update()
        self.assertEqual(e.contents()[0], self.body)
        self.entry.insert("2.end", "\nKudarc: lapozz a 2-höz.\n(Lapozz a 3-hoz)")
        self.app.update()
        e.goto_block(e.blocks[1].label)
        self.assertEqual(len(e.route_buttons), 2)
        e.route_buttons[1].invoke()
        self.assertEqual(self.entry.get("sel.first", "sel.last"), "3")
        self.assertIn("failure", self.entry.tag_names("3.1"))
        self.assertIn("success", self.entry.tag_names("4.2"))
        self.assertEqual(self.book.page(1)[2], self.body)

    def drag(self, start, end):
        for event, (x, y) in [("<Button-1>", start), ("<B1-Motion>", end), ("<ButtonRelease-1>", end)]:
            self.preview.canvas.event_generate(event, x=x, y=y)

    def test_reverse_drag_after_scroll_in_both_columns(self):
        v = self.preview
        for side, offset in [(text("Bal", "Left"), 0), (text("Jobb", "Right"), .4)]:
            v.load(self.image, side)
            v.magnify(2)
            v.canvas.xview_moveto(.2)
            v.canvas.yview_moveto(.3)
            self.drag((220, 90), (20, 10))
            x, y = v.canvas.canvasx(0), v.canvas.canvasy(0)
            expected = (offset + .6*(x+20)/v.width, (y+10)/v.height,
                        offset + .6*(x+220)/v.width, (y+90)/v.height)
            for value, target in zip(v.box, expected):
                self.assertAlmostEqual(value, target)
            box = v.box
            v.reset.invoke()
            self.assertEqual(v.box, box)
            self.drag((10, 10), (12, 12))
            self.assertIsNone(v.box)
            self.assertEqual(v.read.cget("state"), "disabled")
        self.editor.load(2)
        self.assertIsNone(v.image)
        self.assertEqual(v.plus.cget("state"), "disabled")

    def test_replace_and_undo_preserves_blank_lines_and_saved_book(self):
        self.entry.tag_add("sel", "2.0", "4.0")
        self.editor.checked.set(True)
        self.preview.box = (.1, .2, .6, .3)
        with patch.object(self.editor, "start_read") as start:
            self.editor.read_region()
        context = start.call_args.args[-1]
        self.assertEqual(context[-1], "A. Hibás sor.")
        with patch.object(self.editor, "wait_window", side_effect=lambda dialog: dialog.accept()):
            self.editor.review_region(*context, self.image, "A. Új sor.")
        self.assertEqual(self.editor.contents(), (self.body.replace("Hibás", "Új"), False))
        self.assertEqual(self.book.page(1)[2], self.body)
        self.assertIsNone(self.preview.box)
        self.entry.edit_undo()
        self.assertEqual(self.editor.contents()[0], self.body)

    def test_insert_cancel_and_stale_page(self):
        self.entry.mark_set("insert", "4.3")
        self.preview.box = (.1, .2, .6, .3)
        with patch.object(self.editor, "start_read") as start:
            self.editor.read_region()
        context = start.call_args.args[-1]
        self.assertEqual(context[-1], "")
        with patch("story_editor.RegionReview") as dialog, patch.object(self.editor, "wait_window"):
            dialog.return_value.result = None
            self.editor.review_region(*context, self.image, "Új ")
            self.assertEqual(self.editor.contents()[0], self.body)
            dialog.return_value.result = "Új "
            self.editor.review_region(*context, self.image, "Új ")
            self.assertIn("B. Új Marad.", self.editor.contents()[0])
            self.assertEqual(self.book.page(1)[2], self.body)
            self.assertTrue(self.editor.save())
            self.assertIn("B. Új Marad.", self.book.page(1)[2])
            self.editor.load(2)
            self.editor.review_region(*context, self.image, "Új ")
            self.assertEqual(dialog.call_count, 2)

    def test_protected_markers_and_empty_recognition(self):
        self.preview.box = (.1, .2, .6, .3)
        with patch.object(self.editor, "start_read") as start:
            for first, last in [("1.2", "1.3"), ("5.1", "5.4"), ("4.0", "5.1")]:
                self.entry.tag_remove("sel", "1.0", "end")
                self.entry.tag_add("sel", first, last)
                self.editor.read_region()
            start.assert_not_called()
        dialog = RegionReview(self.app, self.image, "eredeti", "")
        dialog.accept()
        self.assertIsNone(dialog.result)
        dialog.entry.insert("1.0", "Kézi javítás.")
        dialog.accept()
        self.assertEqual(dialog.result, "Kézi javítás.")

    def test_relink_pdf_sheet_keeps_draft_original_and_index(self):
        path = self.book.path.parent / "new.pdf"
        self.image.save(path, save_all=True, append_images=[Image.new("RGB", (600, 400), "navy")])
        self.entry.insert("2.end", " Javítás.")
        self.editor.checked.set(True)
        draft = self.editor.contents()
        stored = self.book.page(1)

        def choose(dialog):
            self.assertEqual(dialog.selected, Page(path, 0))
            dialog.number.set("3")
            self.assertIsNone(dialog.selected)
            self.assertEqual(dialog.apply_button.cget("state"), "disabled")
            dialog.number.set("1")
            dialog.forward.invoke()
            self.assertEqual(dialog.selected, Page(path, 1))
            dialog.accept()

        with patch("story_editor.filedialog.askopenfilename", return_value=str(path)), \
                patch.object(self.editor, "wait_window", side_effect=choose), \
                patch("story_editor.messagebox.showerror", side_effect=AssertionError):
            self.preview.source_button.invoke()
        self.assertEqual(self.editor.source, Page(path, 1))
        self.assertGreater(self.preview.image.width, self.preview.image.height)
        self.assertEqual(self.editor.contents(), draft)
        self.assertEqual(self.book.page(1), stored)
        self.assertTrue(self.editor.save())
        self.assertEqual(self.book.page(1), (str(path.resolve()), 1, *draft))
        self.assertIn("Javítás.", self.book.story("1")[1])
        with self.book.connect() as db:
            self.assertEqual(db.execute("SELECT original FROM pages WHERE page=1").fetchone()[0], self.body)

    def test_relink_missing_scan_cancel_navigation_and_discard(self):
        self.editor.load(2)
        stored = self.book.page(2)
        self.assertIsNone(self.preview.image)
        self.assertEqual(self.preview.source_button.cget("state"), "normal")
        path = self.book.path.parent / "page.png"
        with patch("story_editor.filedialog.askopenfilename", return_value=str(path)), \
                patch.object(self.editor, "wait_window", side_effect=lambda d: d.accept()):
            self.preview.source_button.invoke()
        self.assertIsNotNone(self.preview.image)
        with patch("story_editor.messagebox.askyesnocancel", return_value=None) as prompt:
            self.editor.jump(1)
            prompt.assert_called_once()
            self.assertEqual(self.editor.page, 2)
        self.entry.insert("end", " Másik sor.")
        self.preview.source_button.invoke()
        self.assertIsNone(self.preview.image)
        self.assertEqual(self.editor.contents()[0], "# 2\nVége. Másik sor.")
        self.assertEqual(self.book.page(2), stored)

    def test_cancelled_and_unavailable_source_never_overwrite_page(self):
        path = self.book.path.parent / "new.png"
        self.image.save(path)
        stored = self.book.page(1)
        with patch("story_editor.filedialog.askopenfilename", return_value=str(path)), \
                patch.object(self.editor, "wait_window", side_effect=lambda d: d.destroy()):
            self.editor.change_source()
        self.assertEqual(self.editor.source, self.editor.saved_source)
        with patch("story_editor.filedialog.askopenfilename", return_value=str(path)), \
                patch.object(self.editor, "wait_window", side_effect=lambda d: d.accept()):
            self.editor.change_source()
        path.unlink()
        with patch("story_editor.messagebox.showerror") as error:
            self.assertFalse(self.editor.save())
            error.assert_called_once()
        self.assertEqual(self.book.page(1), stored)

    def test_index_error_rolls_back_scan_and_text_together(self):
        stored = self.book.page(1)
        with self.assertRaises(ValueError):
            self.book.edit(1, "# 2\nIsmétlődő rész.", False, source=Page(self.book.path.parent / "new.pdf", 1))
        self.assertEqual(self.book.page(1), stored)
