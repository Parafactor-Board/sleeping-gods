import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import customtkinter as ctk
from PIL import Image

from library import text
from scan_tools import Page
from story_batch_window import BookProofreading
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

    def test_delete_other_page_keeps_draft_and_cancel_does_not_delete(self):
        e = self.editor
        self.entry.insert("end", "\nLapozz a 2-höz.")
        self.app.update()
        draft = e.contents()

        def cancel(dialog):
            self.assertEqual(dialog.rows.curselection(), (0,))
            dialog.confirm()
            self.assertFalse(dialog.result)
            dialog.destroy()

        def remove_second(dialog):
            dialog.rows.selection_clear(0, "end")
            dialog.update_count()
            self.assertEqual(dialog.delete.cget("state"), "disabled")
            dialog.rows.selection_set(1)
            dialog.update_count()
            dialog.delete.invoke()

        with patch.object(e, "wait_window", side_effect=cancel) as wait, \
                patch("story_editor.messagebox.askyesno", side_effect=[False, True]) as prompt:
            e.delete_button.invoke()
            self.assertEqual(prompt.call_args.kwargs["default"], "no")
            self.assertEqual(self.book.pages(), [1, 2])
            wait.side_effect = remove_second
            e.delete_button.invoke()
        self.assertEqual(self.book.pages(), [1])
        self.assertEqual(e.contents(), draft)
        self.assertTrue(e.changed())
        self.assertNotIn("2", e.other_sections)
        self.assertEqual(e.forward.cget("state"), "disabled")

    def test_delete_current_then_all_and_import_again(self):
        e = self.editor
        e.busy = True
        e.controls()
        self.assertEqual(e.delete_button.cget("state"), "disabled")
        e.busy = False
        e.controls()
        self.book.add(5, [Page(self.book.path.parent / "page.png")], ["# 5\nKikötő"])
        e.reload(1)

        def remove_all(dialog):
            dialog.all_button.invoke()
            self.assertEqual(dialog.rows.curselection(), (0, 1))
            dialog.delete.invoke()

        with patch("story_editor.messagebox.askyesno", return_value=True), \
                patch.object(e, "wait_window", side_effect=lambda dialog: dialog.confirm()) as wait:
            e.delete_button.invoke()
            self.assertEqual(e.page, 2)
            self.assertEqual(e.numbers, [2, 5])
            wait.side_effect = remove_all
            e.delete_button.invoke()
        self.app.update()
        self.assertIsNone(e.page)
        self.assertIsNone(e.preview.image)
        self.assertEqual(e.contents(), ("", False))
        self.assertEqual(e.first.get(), "1")
        self.assertEqual(e.delete_button.cget("state"), "disabled")
        self.assertTrue((self.book.path.parent / "page.png").exists())
        self.book.add(1, [Page(self.book.path.parent / "page.png")], ["# 1\nÚjrakezdés"])
        e.reload(1)
        self.assertEqual(e.delete_button.cget("state"), "normal")
        self.assertIsNotNone(e.preview.image)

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

    def test_book_review_requires_consent_and_opens_cached_draft(self):
        e = self.editor
        answer = self.body.replace("Hibás", "Javított")

        def inspect(dialog):
            if isinstance(dialog, BookProofreading):
                self.assertEqual(len(dialog.jobs), 1)
                self.assertIn("USD", dialog.price.cget("text"))
                initial = dialog.estimate
                dialog.model_picker.set("gpt-5.4-mini")
                dialog.update_price()
                self.assertNotEqual(initial, dialog.estimate)
                with patch("story_batch_window.messagebox.askyesno", side_effect=[False, True]) as confirm:
                    dialog.start.invoke()
                    self.assertFalse(dialog.running)
                    self.assertEqual(confirm.call_args.kwargs["default"], "no")
                    self.assertIn(dialog.estimate, confirm.call_args.args[1])
                    self.assertIn("gpt-5.4-mini", confirm.call_args.args[1])
                    dialog.start.invoke()
                self.assertTrue(dialog.running)
                self.assertEqual(dialog.model_picker.cget("state"), "disabled")
                dialog.after(600, self.app.quit)
                self.app.mainloop()
                self.assertFalse(dialog.running)
                self.assertEqual(len(dialog.results), 1)
                self.assertIn("gpt-5.4-mini", dialog.rows.get(0))
                self.assertEqual(dialog.save.cget("state"), "normal")
                with patch("story_batch_window.messagebox.askyesno", return_value=False):
                    dialog.save.invoke()
                dialog.review.invoke()
            else:
                dialog.apply_button.invoke()

        with patch("story_ai.proofread", return_value=(answer, [])) as api, \
                patch.object(e, "wait_window", side_effect=inspect):
            e.batch_button.invoke()
        api.assert_called_once()
        self.assertEqual(api.call_args.kwargs["model"], "gpt-5.4-mini")
        self.assertEqual(e.ai_model.get(), "gpt-5.4-mini")
        self.assertEqual(self.book.page(1)[2], self.body)
        self.assertEqual(e.contents(), (answer, False))
        with patch("story_editor.messagebox.askyesno", return_value=False), patch.object(e, "wait_window") as wait:
            e.batch_button.invoke()
            wait.assert_not_called()
        self.assertEqual(e.contents(), (answer, False))

    def test_ai_consent_and_scan_required(self):
        e = self.editor
        e.ai_model.set("gpt-4.1-mini")
        with patch.object(e, "start_read") as start, \
                patch("story_editor.messagebox.askyesno", side_effect=[False, True]) as confirm:
            e.ai_button.invoke()
            start.assert_not_called()
            self.assertEqual(confirm.call_args.kwargs["default"], "no")
            self.assertIn("USD", confirm.call_args.args[1])
            self.assertIn("gpt-4.1-mini", confirm.call_args.args[1])
            e.ai_button.invoke()
            self.assertEqual(start.call_args.args[2:], ((1, self.body), (1, self.body)))
            e.load(2)
            self.assertEqual(e.ai_button.cget("state"), "disabled")
            e.proofread()
            start.assert_called_once()
        e.load(1)
        e.color_selection("mint")
        with patch("story_editor.messagebox.showinfo") as note, patch.object(e, "start_read") as start:
            e.proofread()
            note.assert_called_once()
            start.assert_not_called()

    def test_ai_accept_is_undoable_and_never_auto_saves(self):
        e = self.editor
        e.checked.set(True)
        suggestion = "# 1\nA. Első.\nO. Utolsó.\n(Lapozz az F12-höz)"
        with patch.object(e, "wait_window", side_effect=lambda dialog: dialog.destroy()) as wait:
            e.review_ai(1, "stale", suggestion, [])
            wait.assert_not_called()
            e.review_ai(1, self.body, suggestion, [])
            self.assertEqual(e.contents(), (self.body, True))
            wait.side_effect = lambda dialog: dialog.apply_button.invoke()
            e.review_ai(1, self.body, suggestion, ["Bal: szám"])
        self.app.update()
        self.assertEqual(e.contents(), (suggestion, False))
        self.assertEqual(self.book.page(1)[2], self.body)
        self.assertEqual(e.blocks[-1].letter, "O")
        e.undo()
        self.assertEqual(e.contents()[0], self.body)

    def test_ai_worker_only_receives_displayed_scan_and_current_text(self):
        e = self.editor
        self.app.geometry("800x520")
        self.app.update()
        self.assertTrue(e.ai_button.winfo_ismapped())
        answer = self.body.replace("Hibás", "Javított")
        with patch("story_editor.messagebox.askyesno", return_value=True), \
                patch("story_ai.proofread", return_value=(answer, [])) as proofread, \
                patch.object(e, "wait_window", side_effect=lambda dialog: dialog.apply_button.invoke()):
            e.ai_button.invoke()
            self.assertTrue(e.busy)
            self.assertEqual(e.ai_button.cget("state"), "disabled")
            self.app.after(400, self.app.quit)
            self.app.mainloop()
            self.assertFalse(e.busy)
            proofread.assert_called_once_with(e.original, (1, self.body), e.cancel.is_set, model="gpt-5.4")
            self.assertEqual(e.contents(), (answer, False))
            self.assertEqual(self.book.page(1)[2], self.body)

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
