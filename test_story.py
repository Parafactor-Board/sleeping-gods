import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import customtkinter as ctk
from PIL import Image, ImageDraw

from atlas import Atlas
from displays import Monitor
from narrator import Narrator
from scan_tools import Page
from story_book import (Book, FAILURE, RETURN, SUCCESS, branch_ranges, condition, failure_modes, parts, routes,
                        spoken, summary, targets, trial_break)
from story_editor import Editor
from story_icons import symbols
from story_ocr import incomplete_links, mark_summaries, markup, retry_link
from story_review import review_pages, unknown_blocks


class StoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.book = Book(self.root)
        self.sources = [Page(self.root / "scan.pdf", i) for i in range(3)]

    def test_import_review_and_replacement_are_atomic(self):
        self.assertFalse(self.book.pages())
        self.assertFalse(self.book.path.exists())
        self.book.add(3, self.sources[:2], ["Címlap\n# 3.1\nEleje", "Vége\nLapozz a 3.10-hez."])
        self.assertEqual(self.book.story("3.1"), (3, "Eleje\nVége\nLapozz a 3.10-hez.", 0))
        self.assertEqual(self.book.report(3), (1, ["3.10"]))
        self.book.edit(3, "# 3.1\nJavított", True)
        self.assertFalse(self.book.story("3.1")[2])
        self.book.edit(4, self.book.page(4)[2], True)
        self.assertTrue(self.book.story("3.1")[2])
        self.book.add(5, self.sources[2:], ["# 3.10\nCél"])
        self.assertEqual(self.book.report(3), (2, []))
        with self.assertRaises(ValueError):
            self.book.add(2, self.sources[:2], ["# 1", "# 2"])
        with self.assertRaises(ValueError):
            self.book.add(3, self.sources[:1], ["# 3.10"], replace=True)
        self.assertEqual(self.book.pages(), [3, 4, 5])
        self.assertEqual(self.book.page(3)[2], "# 3.1\nJavított")
        self.book.add(3, self.sources[:1], ["# 3.1\nCsere"], replace=True)
        self.assertFalse(self.book.story("3.1")[2])

    def test_delete_pages_rebuilds_sections_without_renumbering_or_removing_campaigns(self):
        self.sources[0].path.write_bytes(b"original")
        self.book.add(4, self.sources, ["# 1\nLapozz a 2-höz.", "Folytatás.\n# 2 [Laukat]\nCél.",
                                       "További sor.\n# 3\nVége."])
        for n in (4, 5):
            self.book.edit(n, self.book.page(n)[2], True, marks=[("mint", "1.0", "1.2")])
        self.book.pin("map.jpg", "2", .2, .4)
        with self.book.connect() as db:
            db.execute("INSERT INTO campaigns VALUES(1,'Test',1,'today','{}')")
            db.execute("INSERT INTO campaign_log VALUES(1,1,'today','2','note')")
        self.book.delete_pages([5])
        self.assertEqual(self.book.pages(), [4, 6])
        self.assertEqual(self.book.story("1"), (4, "Lapozz a 2-höz.", 1))
        self.assertEqual(self.book.report(4), (2, ["2"]))
        self.assertIsNone(self.book.story("2"))
        self.assertIsNone(self.book.author("2"))
        self.assertTrue(self.book.marks(4))
        self.assertFalse(self.book.marks(5))
        self.book.delete_pages([4, 6])
        self.assertEqual(self.book.pages(), [])
        self.assertEqual(self.book.report(4), (0, []))
        self.assertEqual(self.book.locate("2"), [("map.jpg", .2, .4)])
        self.assertEqual(self.sources[0].path.read_bytes(), b"original")
        with self.book.connect() as db:
            self.assertEqual(db.execute("SELECT name FROM campaigns").fetchall(), [("Test",)])
            self.assertEqual(db.execute("SELECT entry FROM campaign_log").fetchall(), [("note",)])
            for table in ("pages", "page_marks", "stories", "links", "credits"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
        self.book.add(1, self.sources[:1], ["# 2\nÚj szöveg."])
        self.assertEqual(self.book.story("2"), (1, "Új szöveg.", 0))

    def test_deletion_is_atomic_for_stale_selection_or_failed_rebuild(self):
        self.book.add(1, self.sources, ["# 1\nEgy", "# 2\nKettő", "# 3\nHárom"])
        self.book.edit(1, "# 1\nJavítás", True, marks=[("mint", "1.0", "1.2")])
        self.book.delete_pages([])
        with self.assertRaises(ValueError):
            self.book.delete_pages([1, 99])
        with patch.object(self.book, "rebuild", side_effect=ValueError("failed")), self.assertRaises(ValueError):
            self.book.delete_pages([1, 3])
        self.assertEqual(self.book.pages(), [1, 2, 3])
        self.assertEqual(self.book.story("1"), (1, "Javítás", 1))
        self.assertTrue(self.book.marks(1))
        self.book.delete_pages([3, 1])
        self.assertEqual(self.book.pages(), [2])

    def test_gaps_and_unresolved_headings_stop_narration(self):
        self.book.add(1, self.sources[:1], ["# 1\nEgy\n# ?\nRejtett"])
        self.book.add(3, self.sources[1:2], ["Másik lap\n# 2\nKettő"])
        self.assertEqual(self.book.story("1")[1], "Egy")
        with self.assertRaises(ValueError):
            self.book.edit(1, "# ?\nHiányos", True)
        with self.assertRaises(ValueError):
            self.book.edit(1, "# 2\nDupla", True)

    def test_choice_and_outcome(self):
        body, choices = parts("Kezdés\nA. Nézz be a\nkapun.\nÉSZLELÉS 5\nKudarc: lapozz a 3.10-hez.\n"
                              "(Lapozz a 3.1-hez)\nB. Várj.\nTérj vissza a hajóra.")
        self.assertEqual(body, "Kezdés")
        self.assertEqual(choices[0][0], "A. Nézz be a kapun.")
        self.assertEqual([key for _, key in routes(choices[0][1])], ["3.1", "3.10"])
        self.assertEqual(spoken(choices[0][1]), "")
        self.assertEqual(targets("Lapozz a 4. I -hez."), [])
        self.assertEqual(trial_break("Kezdés\nKÜZDELEM: 4\nTitok"), ("Kezdés\nKÜZDELEM: 4", "Titok"))

    def test_symbol_geometry_and_summary_wrapping(self):
        image = Image.new("L", (480, 260), 255)
        draw = ImageDraw.Draw(image)
        draw.rectangle((60, 24, 126, 90), outline=0, width=5)
        draw.rectangle((68, 130, 114, 164), outline=0, width=2)
        draw.line((91, 130, 91, 164), fill=0, width=2)
        draw.rectangle((68, 130, 114, 132), fill=255)
        draw.line((69, 133, 79, 130, 91, 134, 103, 130, 113, 133), fill=0, width=2)
        icons = list(symbols(image))
        self.assertEqual([label for label, _ in icons], ["book"])
        rows = [{"x": 68, "y": 130, "t": "IQ Két soros"},
                {"x": 70, "y": 184, "t": "rövidítés."},
                {"x": 70, "y": 240, "t": "KÜZDELEM: 3"}]
        body = "\n".join(line for _, line in mark_summaries(rows, icons))
        self.assertEqual(summary(body), "Két soros rövidítés.")
        self.assertEqual(spoken("Hosszú változat.\n" + body), "Hosszú változat.")
        self.assertEqual(trial_break("ÉSZLELÉS 6\n" + body)[0], "ÉSZLELÉS 6")

    def test_credits_preserve_ids_and_allow_corrections(self):
        image = Image.new("L", (520, 350), 255)
        rows = [{"x": 60, "y": 93, "h": 80, "t": "17"}]
        with patch("story_ocr.symbols", return_value=[("Asplund", (190, 100, 256, 167))]):
            heading = markup(rows, image, None)
        self.assertEqual(heading, "# 17 [Asplund]")
        self.book.add(1, self.sources[:1], [heading + "\nElső\n# 17.1\nMásodik\n# 18\nHarmadik"])
        self.assertEqual(self.book.author("17.1"), "Brenna Asplund")
        self.assertIsNone(self.book.author("18"))
        self.assertEqual(self.book.story("17")[1], "Első")
        self.book.edit(1, "# 17 [Laukat]\nElső", True)
        self.assertEqual(self.book.author("17"), "Malorie & Ryan Laukat")

    def test_ordered_conditions(self):
        body = ("Ha rendelkezel a 12-es kalandkártyával, lapozz a 9.1-hez. "
                "Amennyiben rendelkezel a FÉNY kulcsszóval,\nlapozz a 9.4-hez.\nTovább")
        first, rest = condition(body)
        second, rest = condition(rest)
        self.assertEqual((targets(first), targets(second), rest), (["9.1"], ["9.4"], "Tovább"))

    def test_common_jump_only_for_clear_shared_penalty(self):
        self.assertEqual(routes("ERŐ 5\nKudarc: -3 élet. (A hatást\nalkalmazzátok.)\n(Lapozz a 2.1-hez)"),
                         [(SUCCESS, "2.1"), (FAILURE, "2.1")])
        self.assertEqual(len(routes("Kudarc: lapozz a 2.1-hez.")), 1)
        self.assertNotIn(SUCCESS, dict(routes("Kudarc: más módban lapozz a 2.1-hez.\nLapozz a 2.2-höz.")))

    def test_ocr_choice_boundaries_and_modes(self):
        body = ("# 1.2\nA. Harcolj.\nKÜZDELEM: 9\nKudarc: Amennyiben brutális módban játszol, lapozz\n"
                "a H1.3 -hoz. Ha normál módban játszol,folytasd az 1.3-ľĹ7\n(Lapozz\n"
                "B. Kérdezd meg,\nmi történt.\nRAVASZSÁG 10\nKudarc: lapozz az 1.5-höz.\n(Lapozz az 1.4-hez)\n"
                "# 1.3\nMásik rész.")
        a, b = branch_ranges(body)
        self.assertEqual(a[:2], ("1.2", "A"))
        self.assertEqual(b[:2], ("1.2", "B"))
        self.assertNotIn("B.", a[-1])
        self.assertTrue(b[-1].startswith("RAVASZSÁG 10"))
        self.assertNotIn("Másik", b[-1])
        modes = failure_modes(a[-1])
        self.assertEqual((modes.normal, modes.brutal, modes.success), ("1.3", "H1.3", None))
        self.assertNotIn("H1.3", modes.normal_rule)
        self.assertEqual(failure_modes(a[-1] + " az 1.6-hoz)").success, "1.6")
        self.assertEqual(routes(b[-1]), [(SUCCESS, "1.4"), (FAILURE, "1.5")])

    def test_repair_skips_complete_and_wrapped_links(self):
        body = "Kudarc: lapozz\na H1.3-hoz. Folytasd az\n1.4-gyel.\n(Lapozz az\nB. Másik út.\n(Lapozz a 4-hez)"
        self.assertEqual([m[0] for m in incomplete_links(body)], ["Lapozz az"])

    def test_review_separates_unreadable_links_from_unscanned_targets(self):
        pages = {2: "# 1.2\nA. Első.\nKudarc: lapozz\na H1.3-hoz.\n(Lapozz\nB. Második.\nLapozz",
                 3: "az 1.3-hoz.\n# 1.3\nKikötő.\n# ?\nLapozz a 42-höz.\n(Lapozz az"}
        issues, missing = review_pages(pages)
        self.assertEqual([(i.page, i.line, i.kind) for i in issues],
                         [(2, 5, "link"), (3, 4, "heading"), (3, 6, "link")])
        self.assertEqual([(i.section, i.choice, i.target) for i in missing], [("1.2", "A", "H1.3")])
        self.assertEqual(pages[2][missing[0].start:missing[0].end], "H1.3")
        self.assertEqual(issues[-1].section, "")
        pages[4] = "# H1.3\nMásik ág."
        self.assertEqual(review_pages(pages)[1], [])
        pages[5] = "# 1.3\nIsmétlés."
        self.assertEqual(review_pages(pages)[0][-1].kind, "duplicate")

    def test_review_jump_respects_drafts_and_cancelled_navigation(self):
        self.book.add(1, self.sources[:2], ["# 1\nLapozz a 2-höz.", "# 2\nA. Indulj.\n(Lapozz"])
        app = ctk.CTk()
        try:
            editor = Editor(app, self.book, 1)
            app.update()
            editor.editor.insert("end", "\n# ?")
            app.update()
            draft = editor.contents()
            pages = self.book.transcripts()
            pages[1] = draft[0]
            here, there = review_pages(pages)[0]
            with patch("story_editor.BookReview") as window, patch.object(editor, "wait_window"), \
                    patch("story_editor.messagebox.askyesnocancel", side_effect=[None, False]) as prompt:
                window.return_value.result = here
                editor.review_book()
                self.assertEqual(window.call_args.args[1][1], draft[0])
                prompt.assert_not_called()
                self.assertEqual(editor.editor.get("sel.first", "sel.last"), "# ?")
                window.return_value.result = there
                editor.review_book()
                self.assertEqual(editor.page, 1)
                self.assertEqual(editor.contents(), draft)
                editor.review_book()
                self.assertEqual(editor.page, 2)
                self.assertEqual(editor.editor.get("sel.first", "sel.last"), "Lapozz")
                self.assertEqual(editor.repair_button.cget("state"), "normal")
                self.assertNotIn("# ?", self.book.page(1)[2])
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_assign_only_selected_lines_in_unknown_block(self):
        body = "# 1\nKezdés\n# ? [Laukat]\nElőtte\nEgy\nKettő\nUtána\n# 2\nVége"
        block, = unknown_blocks(body)
        self.assertEqual((block.heading, block.lines), (3, ("Előtte", "Egy", "Kettő", "Utána")))
        self.assertEqual(block.assign(1, 3, "1.4"), "# ? [Laukat]\nElőtte\n# 1.4\nEgy\nKettő\n# ?\nUtána")
        self.assertEqual(block.assign(0, 4, "H1.5"), "# H1.5 [Laukat]\nElőtte\nEgy\nKettő\nUtána")
        self.assertTrue(block.assign(0, 4, "1.5", continues=True).endswith("\n# ?"))
        for first, stop, key in [(0, 0, "1.4"), (0, 5, "1.4"), (1, 3, "1.a")]:
            with self.assertRaises(ValueError):
                block.assign(first, stop, key)

    def test_assign_section_preview_undo_save_and_reindex(self):
        body = "# ?\nElső sor.\nMásodik sor.\nMaradék.\n# 2\nLezárás."
        self.book.add(1, self.sources[:2], ["# 1\nLapozz az 1.4-hez.\nLapozz az 1.5-höz.", body])
        app = ctk.CTk()
        try:
            editor = Editor(app, self.book, 2)
            app.update()

            def select(dialog):
                self.assertEqual(dialog.key.get(), "")
                self.assertEqual(dialog.key.cget("values"), ["1.4", "1.5"])
                dialog.preview.tag_add("sel", "1.2", "3.0")
                self.assertEqual(dialog.selection(), (0, 2))
                dialog.key.set("2")
                dialog.accept()
                self.assertIsNone(dialog.result)
                dialog.key.set("1,4")
                dialog.accept()

            with patch.object(editor, "wait_window", side_effect=select):
                editor.assign_section()
                app.update()
                self.assertEqual(self.book.page(2)[2], body)
                self.assertIn("# 1.4\nElső sor.\nMásodik sor.\n# ?\nMaradék.", editor.contents()[0])
                editor.editor._textbox.edit_undo()
                app.update()
                self.assertEqual(editor.contents()[0], body)
                editor.assign_section()
                self.assertTrue(editor.save())
            self.assertEqual(self.book.story("1.4")[1], "Első sor.\nMásodik sor.")
            self.assertEqual(self.book.story("2")[1], "Lezárás.")
            self.assertEqual(self.book.report(1)[1], ["1.5"])
            self.assertEqual(editor.unknown[0].lines, ("Maradék.",))
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_retry_needs_consistent_numbers_from_the_same_instruction(self):
        image = Image.new("L", (600, 140), 255)
        row = {"y": 38, "h": 30, "t": "Vége. (Lapozz"}
        for readings, expected in [
            (("Lapozz 1.3-hoz", "Lapozz űz 1.3-hoz", "Lapozz"), "1.3"),
            (("Lapozz H1.3", "Lapozz 1.3", "Lapozz 1.3"), None),
            (("Lapozz H1.3", "Lapozz", "Lapozz"), None),
        ]:
            with patch("story_ocr.recognize", side_effect=[[{"t": s}] for s in readings]):
                crop, target = retry_link(None, image, row, lambda: False)
                self.assertEqual(crop.size, (600, 75))
                self.assertEqual(target, expected)
        row["t"] = "Lapozz a 2-höz. (Lapozz"
        self.assertIsNone(retry_link(None, image, row, lambda: False)[1])

    def test_link_review_is_undoable_and_updates_only_on_save(self):
        body = ("# 1\nKÜZDELEM: 2\nKudarc: Ha brutális módban játszol, lapozz a H2-höz.\n"
                "Ha normál módban játszol, folytasd a 2-vel. (Lapozz\n# 2\nKikötő.")
        self.book.add(1, self.sources[:1], [body])
        app = ctk.CTk()
        try:
            editor = Editor(app, self.book, 1)
            app.update()
            with patch("story_editor.LinkReview") as dialog, patch.object(editor, "wait_window"):
                dialog.return_value.target = None
                editor.repair()
                self.assertEqual(editor.contents()[0], body)
                dialog.return_value.target = "2"
                editor.repair()
                app.update()
                self.assertIn("(Lapozz 2)", editor.contents()[0])
                self.assertFalse(editor.broken)
                self.assertEqual(self.book.page(1)[2], body)
                editor.editor._textbox.edit_undo()
                app.update()
                self.assertEqual(editor.contents()[0], body)
                editor.repair()
                self.assertTrue(editor.save())
            modes = failure_modes(self.book.story("1")[1])
            self.assertEqual((modes.success, modes.normal, modes.brutal), ("2", "2", "H2"))
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_mode_changes_both_windows_without_advancing(self):
        self.book.add(1, self.sources[:1], [
            "# 1\nA. Menj tovább.\nKÜZDELEM: 9\nKudarc: Ha brutális módban játszol, lapozz a H2-höz.\n"
            "Ha normál módban játszol, folytasd a 2-vel. (Lapozz a 3-hoz)\n# 2\nNormál ág.\n# 3\nSiker."])
        app = ctk.CTk()
        try:
            reader = Narrator(app, self.root)
            reader.pack()
            reader.open("1")
            stage = reader.open_stage()
            stage.buttons[0].invoke()
            self.assertEqual(stage.buttons[1].cget("text"), f"{FAILURE}  →  2")
            self.assertNotIn("H2", reader.current_body)
            stage.mode_picker["menu"].invoke(1)
            self.assertEqual(reader.mode_picker.get(), reader.MODES["brutal"])
            self.assertEqual(stage.buttons[0].cget("text"), f"{SUCCESS}  →  3")
            self.assertEqual(stage.buttons[1].cget("text"), f"{FAILURE}  →  H2")
            self.assertEqual(len(reader.history), 1)
            with patch("narrator.messagebox.showinfo") as missing:
                stage.buttons[1].invoke()
                missing.assert_called_once()
                self.assertEqual(reader.key, "1")
            self.assertEqual(Narrator(app, self.root).mode, "brutal")
            reader.change_mode(reader.MODES["normal"])
            self.assertEqual(stage.mode_label.get(), reader.MODES["normal"])
            stage.buttons[1].invoke()
            self.assertEqual(reader.key, "2")
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_ship_instructions_and_ocr_fragments(self):
        for phrase in ("Térj vissza\na hajóra.", "Térjetek vissza a hajóra!", "Térj hajóra.",
                       "Vissza a hajóra.", "vissza a\nhajóra."):
            self.assertRegex(phrase, RETURN)
        for phrase in ("Menj fel a hajóra és kutasd át.", "Leereszkedik a hajóra.", "Térj vissza a partra."):
            self.assertNotRegex(phrase, RETURN)

    def test_ship_and_manual_jump_history_in_both_windows(self):
        self.book.add(1, self.sources[:1], [
            "# 1\nA parton.\nA. Indulj\nTérj hajóra.\nB. Várj.\nMaradsz.\n# H1.3\nMásik ág."])
        app = ctk.CTk()
        try:
            reader = Narrator(app, self.root)
            reader.pack(fill="both", expand=True)
            reader.open("1")
            stage = reader.open_stage()
            app.update()
            self.assertEqual(len(stage.buttons), 2)
            stage.buttons[0].invoke()
            self.assertEqual(len(stage.buttons), 1)
            self.assertIn("hajóra", stage.buttons[0].cget("text"))
            reader.actions.winfo_children()[0].invoke()
            app.update()
            self.assertTrue(reader.on_ship)
            self.assertTrue(reader.ship_pad.winfo_ismapped())
            self.assertTrue(stage.ship_pad.winfo_ismapped())
            self.assertIsNone(app.grab_current())
            self.assertIn("A hajón", stage.body.get("1.0", "end"))
            self.assertEqual(reader.heading.cget("text"), stage.heading.cget("text"))
            self.assertFalse(stage.buttons)
            self.assertFalse(reader.message)
            pad = stage.ship_pad
            self.assertEqual(pad.keys["✓"].cget("state"), "disabled")
            pad.keys["H"].invoke()
            stage.mode_picker["menu"].invoke(1)
            self.assertTrue(reader.on_ship)
            stage.jump_button.invoke()
            self.assertIs(reader.pad, pad)
            for key in "1.43⌫⌫3":
                pad.keys[key].invoke()
            self.assertEqual(pad.value, "H1.3")
            self.assertTrue(reader.on_ship)
            pad.keys["✓"].invoke()
            self.assertFalse(pad.winfo_exists())
            self.assertIsNone(reader.ship_pad)
            self.assertIsNone(stage.ship_pad)
            self.assertEqual(reader.key, "H1.3")
            self.assertFalse(reader.on_ship)
            self.assertIn("Másik ág.", stage.body.get("1.0", "end"))
            stage.back.invoke()
            self.assertTrue(reader.on_ship)
            self.assertEqual(stage.ship_pad.value, "")
            reader.back.invoke()
            self.assertEqual(reader.choice_title, "A. Indulj")
            self.assertEqual(reader.key, "1")
            self.assertIn("hajóra", stage.buttons[0].cget("text"))
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_inline_ship_pad_works_without_opening_jump_dialog(self):
        self.book.add(1, self.sources[:1], ["# 1\nTérj vissza a hajóra.\n# 2\nA parton."])
        app = ctk.CTk()
        try:
            reader = Narrator(app, self.root)
            reader.pack(fill="both", expand=True)
            reader.open("1")
            reader.actions.winfo_children()[0].invoke()
            stage = reader.open_stage()
            stage.geometry("540x360")
            app.update()
            pad = stage.ship_pad
            self.assertTrue(pad.atlas)
            self.assertFalse(reader.ship_pad.atlas)
            for key in "99✓":
                pad.keys[key].invoke()
            app.update()
            self.assertTrue(pad.note.winfo_ismapped())
            self.assertIsNone(app.grab_current())
            self.assertTrue(reader.on_ship)
            self.assertLessEqual(pad.card.winfo_y() + pad.card.winfo_height(), pad.winfo_height())
            for key in "×2✓":
                pad.keys[key].invoke()
            self.assertEqual(reader.key, "2")
            reader.undo()
            reader.ship_pad.keys["2"].invoke()
            reader.ship_pad.keys["✓"].invoke()
            self.assertEqual(reader.key, "2")
            self.assertIn("A parton.", stage.body.get("1.0", "end"))
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_player_artwork_yields_space_to_long_text(self):
        self.book.add(1, self.sources[:1], [
            "# 1\nA parton.\nLapozz a 2-höz.\n# 2\n" + "A hullámok közt. " * 120 +
            "\nTérj vissza a hajóra."])
        app = ctk.CTk()
        try:
            app.geometry("660x540")
            reader = Narrator(app, self.root)
            reader.pack(fill="both", expand=True)
            reader.open("1")
            stage = reader.open_stage()
            app.update()
            self.assertIsNotNone(stage.illustration)
            self.assertFalse(stage.page_scroll.winfo_ismapped())
            self.assertEqual(stage.body.yview(), (0.0, 1.0))
            stage.geometry("540x360")
            stage.buttons[0].invoke()
            app.update()
            self.assertEqual(reader.key, "2")
            self.assertTrue(stage.page_scroll.winfo_ismapped())
            self.assertIsNone(stage.illustration)
            self.assertTrue(stage.buttons[0].winfo_ismapped())
            stage.body.yview_moveto(1)
            app.update()
            self.assertEqual(stage.body.yview()[1], 1.0)
            stage.back.invoke()
            stage.geometry("940x650")
            app.update()
            self.assertIsNotNone(stage.illustration)
            self.assertFalse(stage.page_scroll.winfo_ismapped())
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_jump_missing_cancel_and_incomplete_success_route(self):
        self.book.add(1, self.sources[:1], [
            "# 3.10\nKudarc: Ha brutális módban játszol, lapozz a H2-höz.\n"
            "Ha normál módban játszol, folytasd a 2-vel. (Lapozz\n# 2\nA. Vissza a hajóra."])
        app = ctk.CTk()
        try:
            reader = Narrator(app, self.root)
            reader.pack(fill="both", expand=True)
            stage = reader.open_stage()
            app.update()
            reader.jump_button.invoke()
            pad = reader.pad
            self.assertIs(pad.master, reader)
            for key in "99✓":
                pad.keys[key].invoke()
            self.assertTrue(pad.winfo_exists())
            self.assertIsNone(reader.state)
            self.assertIn("Nincs", pad.note.cget("text"))
            for key in "×3.10✓":
                pad.keys[key].invoke()
            self.assertEqual(reader.key, "3.10")
            self.assertFalse(reader.history)
            stage.buttons[0].invoke()
            self.assertIs(reader.pad.master, stage)
            reader.pad.cancel.invoke()
            self.assertEqual(reader.key, "3.10")
            self.assertFalse(reader.history)
            reader.actions.winfo_children()[0].invoke()
            self.assertIs(reader.pad.master, reader)
            reader.pad.keys["2"].invoke()
            reader.pad.keys["✓"].invoke()
            self.assertEqual(reader.key, "2")
            stage.buttons[0].invoke()
            self.assertTrue(reader.on_ship)
            reader.home()
            self.assertFalse(reader.on_ship)
            self.assertFalse(reader.history)
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_player_window_uses_reader_actions_and_history(self):
        self.book.add(1, self.sources[:1], [
            "# 2\nA parton álltok.\nA. Indulj.\nÉSZLELÉS 5\nKudarc: lapozz a 3.10-hez.\n"
            "(Lapozz a 3.1-hez)\nB. Várj.\nKÜZDELEM: 3\nRejtett folytatás.\n"
            "# 3.1\nSikerág.\nTérj vissza a hajóra.\n# 3.10\nKudarcág.\n"
            "# 4\nERŐ 6\nKudarc: -4 élet.\nÚj részlet.\n[könyv] Összegzés."])
        app = ctk.CTk()
        try:
            reader = Narrator(app, self.root)
            reader.pack(fill="both", expand=True)
            reader.open("2")
            stage = reader.open_stage()
            app.update()
            self.assertIs(stage, reader.open_stage())
            self.assertNotIn("Kudarc", stage.body.get("1.0", "end"))
            self.assertEqual([b.cget("text") for b in stage.buttons], ["A. Indulj.", "B. Várj."])
            stage.buttons[0].invoke()
            self.assertIn("2", stage.heading.cget("text"))
            self.assertIn("ÉSZLELÉS", stage.body.get("1.0", "end"))
            self.assertEqual([b.cget("text") for b in stage.buttons], [f"{SUCCESS}  →  3.1", f"{FAILURE}  →  3.10"])
            stage.buttons[1].invoke()
            self.assertEqual(reader.key, "3.10")
            self.assertIn("Kudarcág.", reader.body.get("1.0", "end"))
            stage.back.invoke()
            self.assertIn("A. Indulj.", stage.body.get("1.0", "end"))
            reader.actions.winfo_children()[0].invoke()
            self.assertIn("Sikerág.", stage.body.get("1.0", "end"))
            reader.undo()
            reader.undo()
            stage.buttons[1].invoke()
            self.assertNotIn("Rejtett", stage.body.get("1.0", "end"))
            stage.buttons[0].invoke()
            self.assertIn("Rejtett", stage.body.get("1.0", "end"))
            reader.open("4")
            self.assertEqual([b.cget("text") for b in stage.buttons], [SUCCESS, FAILURE])
            self.assertNotIn("Összegzés.", stage.body.get("1.0", "end"))
            stage.buttons[1].invoke()
            self.assertIn("Összegzés.", stage.body.get("1.0", "end"))
            stage.destroy()
            self.assertIsNone(reader.stage)
            self.assertIn("Új részlet.", reader.open_stage().body.get("1.0", "end"))
            reader.home()
            self.assertFalse(reader.stage.buttons)
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_map_to_reader(self):
        maps = self.root / "maps"
        maps.mkdir()
        for name in ("02.jpg", "03.jpg"):
            Image.new("RGB", (220, 300), "teal").save(maps / name)
        self.book.add(1, self.sources[:1], ["# 2 [Laukat]\nPart\n[könyv] Röviden.\nA. Indulj.\n"
                                            "(Lapozz a 2.1-hez)\n# 2.1\nTérj vissza a hajóra."])
        with patch.dict(os.environ, KERET_ROOT=str(self.root), KERET_TABLE_SCREEN="{}"), \
                patch("atlas.displays.monitors", return_value=[]), \
                patch("atlas.simpledialog.askstring", return_value="2"), \
                patch("narrator.messagebox.showinfo") as missing:
            app = Atlas(self.root / "settings.json")
            try:
                app.update()
                canvas = app.canvas
                x, y, w, h = app.viewport()
                canvas.event_generate("<Button-3>", x=round(x+.75*w), y=round(y+.5*h))
                app.update()
                self.assertEqual(self.book.pins(maps / "03.jpg")[0][0], "2")
                reader = app.narrator
                stage = reader.open_stage()
                app.update()
                target = Monitor("table", (0, 0, 1200, 800), (0, 0, 1200, 780))
                calibration = {"device": "table", "insets": {"left": .1}}
                with patch.object(app.table_settings, "current", return_value=calibration), \
                        patch("displays.monitors", return_value=[target]), patch("displays.place") as place:
                    stage.toggle_full()
                    place.assert_called_once_with(stage, target, calibration, True, (940, 650))
                    stage.toggle_full()
                    self.assertFalse(stage.full)
                self.assertEqual(app.tabs.get(), app.story_tab)
                self.assertNotIn("hajóra", reader.message)
                self.assertIn("Laukat", reader.heading.cget("text"))
                self.assertNotIn("Röviden", reader.message)
                self.assertEqual(reader.recap, "Röviden.")
                self.assertEqual(reader.brief.cget("state"), "normal")
                reader.actions.winfo_children()[0].invoke()
                self.assertEqual(reader.brief.cget("state"), "disabled")
                reader.actions.winfo_children()[0].invoke()
                self.assertEqual(reader.key, "2.1")
                reader.open("99")
                missing.assert_called_once()
                self.assertEqual(reader.key, "2.1")
                reader.home()
                app.rotate(1)
                app.update()
                x, y, w, h = app.viewport()
                canvas.event_generate("<Button-1>", x=round(x+.5*w), y=round(y+.75*h))
                self.assertEqual(reader.key, "2")
                self.assertIn("Part", stage.body.get("1.0", "end"))
            finally:
                for job in app.tk.call("after", "info"):
                    app.tk.call("after", "cancel", job)
                app.destroy()
