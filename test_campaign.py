import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from atlas import Atlas
from campaign import Campaign, names
from scan_tools import Page
from story_book import Book


STORY = "# 1\nPart.\nA. Indulj!\nTérj vissza a hajóra.\nB. Maradj!\nTitkos ág.\n# 2\nKikötő."


class CampaignTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.book = Book(self.root)
        self.book.add(1, [Page(self.root / "scan.png")], [STORY])
        self.state = dict(mode="normal", map="north.png", turns=2, ship=["south.png", .2, .7],
                          trail=[("1", "Térj vissza a hajóra.", "A. Indulj!")], keywords=["Köd"])

    def test_names_revisions_and_portable_sheets(self):
        voyage = Campaign(self.book, "  Hétfő ")
        voyage.save(self.state, "A. Indulj!")
        self.assertEqual(names(self.book), ["Hétfő"])
        for name in ("HÉTFŐ", "  ", "x" * 49):
            with self.assertRaises(ValueError):
                Campaign(self.book, name).save(self.state)
        pages = ["new/south.png", "new/north.png"]
        other, state, warnings = Campaign.load(self.book, voyage.name, pages)
        self.assertFalse(warnings)
        self.assertEqual(state["index"], 1)
        self.assertEqual(state["ship"], [0, .2, .7])
        self.assertEqual(state["trail"], self.state["trail"])
        voyage.save(self.state, "Új")
        with self.assertRaises(ValueError):
            other.save(self.state, "Régi")
        self.assertEqual([e[2] for e in voyage.entries()], ["Új", "A. Indulj!"])
        _, state, warnings = Campaign.load(self.book, voyage.name, pages + ["other/south.png"])
        self.assertIsNone(state["ship"])
        self.assertTrue(warnings)

    def test_edited_and_removed_sections_do_not_restore_stale_choices(self):
        voyage = Campaign(self.book, "Próba")
        voyage.save(self.state, "Indulás")
        self.book.edit(1, STORY.replace("Part.", "Erdő."), True)
        _, state, warnings = Campaign.load(self.book, voyage.name, ["north.png", "south.png"])
        self.assertTrue(warnings)
        self.assertEqual(state["trail"], [("1", self.book.story("1")[1], "")])
        self.book.edit(1, "# 2\nKikötő.", True)
        _, state, warnings = Campaign.load(self.book, voyage.name, ["north.png", "south.png"])
        self.assertTrue(warnings)
        self.assertEqual(state["trail"], [])
        self.assertEqual(voyage.entries()[0][2], "Indulás")

    def launch(self):
        app = Atlas(self.root / "settings.json")
        app.hide_map()
        app.tabs.set(app.log_tab)
        app.update()
        return app

    @staticmethod
    def shutdown(app):
        for job in app.tk.call("after", "info"):
            app.tk.call("after", "cancel", job)
        app.destroy()

    def test_player_journal_stays_inside_display_and_shares_one_save(self):
        app = self.launch()
        try:
            reader, main = app.narrator, app.journal
            stage = reader.open_stage()
            stage.geometry("540x360")
            app.update()
            stage.log_button.invoke()
            panel = stage.journal
            app.update()
            self.assertIs(panel.winfo_toplevel(), stage)
            self.assertTrue(panel.winfo_ismapped())
            self.assertGreater(panel.log.winfo_height(), 80)
            with patch("journal.simpledialog.askstring", return_value="Esti játék") as prompt:
                panel.new.invoke()
            self.assertIs(prompt.call_args.kwargs["parent"], stage)
            self.assertIs(main.active, panel.active)
            reader.open("1")
            panel.word.insert(0, "Iránytű")
            panel.add_word.invoke()
            self.assertEqual(main.keywords, ["Iránytű"])
            main.note.insert(0, "Itt tartunk.")
            main.add_note.invoke()
            self.assertEqual(main.log.get("1.0", "end"), panel.log.get("1.0", "end"))
            before = reader.state, list(reader.history), main.active.revision
            stage.return_button.invoke()
            app.update()
            self.assertFalse(panel.winfo_ismapped())
            self.assertEqual(before, (reader.state, reader.history, main.active.revision))
            stage.buttons[0].invoke()
            reader.board_ship()
            stage.log_button.invoke()
            app.update()
            self.assertTrue(panel.winfo_ismapped())
            stage.escape(None)
            self.assertTrue(reader.on_ship)
            stage.log_button.invoke()
            panel.resume.invoke()
            app.update()
            self.assertTrue(stage.ship_pad.winfo_ismapped())
            self.assertFalse(panel.winfo_ismapped())
            self.assertEqual(app.tabs.get(), app.log_tab)
            stage.destroy()
            self.assertEqual(main.session.views, [main])
            reader.undo()
            self.assertEqual(reader.choice_title, "A. Indulj!")
        finally:
            self.shutdown(app)

    def test_two_campaigns_stage_and_restart(self):
        maps = self.root / "maps"
        maps.mkdir()
        for name in ("north.png", "south.png"):
            Image.new("RGB", (160, 90)).save(maps / name)
        app = self.launch()
        try:
            j, reader = app.journal, app.narrator
            self.assertIsNone(j.active)
            with patch("journal.simpledialog.askstring", return_value="Dél"):
                j.create()
            app.go_to(1)
            app.toggle_marker()
            app.place_ship(.35, .62)
            app.rotate(1)
            reader.open("1")
            stage = reader.open_stage()
            stage.buttons[0].invoke()
            branch = reader.state
            self.assertEqual(branch[2], "A. Indulj!")
            reader.change_mode(reader.MODES["brutal"])
            j.word.insert(0, "Köd")
            j.keyword()
            j.word.insert(0, "KÖD")
            j.keyword()
            self.assertEqual(j.keywords, ["Köd"])
            j.note.insert(0, "Holnap folytatjuk.")
            j.note_event()
            count = len(j.active.entries())
            self.assertFalse(reader.jump_to("99"))
            self.assertEqual(len(j.active.entries()), count)
            with patch("journal.simpledialog.askstring", return_value="Észak"), \
                    patch("journal.messagebox.askyesnocancel", return_value=False):
                j.create()
            self.assertFalse(j.keywords)
            self.assertIsNone(reader.state)
            self.assertIsNone(app.ship)
            app.go_to(0)
            app.rotate(1)
            reader.change_mode(reader.MODES["normal"])
            reader.jump_to("2")
            reader.board_ship()
            j.picker.set("Dél")
            reader.auto_read.select()
            with patch.object(reader, "read") as read:
                j.open_selected()
                read.assert_not_called()
            reader.auto_read.deselect()
            self.assertEqual(app.tabs.get(), app.story_tab)
            self.assertEqual(reader.state, branch)
            self.assertEqual(reader.mode, "brutal")
            self.assertEqual(stage.mode_label.get(), reader.MODES["brutal"])
            self.assertEqual(app.ship, [1, .35, .62])
            self.assertEqual((app.index, app.turns), (1, 1))
            self.assertEqual(j.keywords, ["Köd"])
            self.assertEqual(len(j.active.entries()), count)
            log = j.log.get("1.0", "end")
            self.assertIn("Holnap folytatjuk.", log)
            self.assertIn("A. Indulj!", log)
            self.assertNotIn("Titkos ág", log)
            self.assertNotIn("Maradj", log)
            reader.undo()
            self.assertEqual(reader.state[2], "")
            self.assertEqual(len(j.active.entries()), count + 1)
            j.keyword("Köd")
            self.assertFalse(j.keywords)
            j.close_campaign()
            self.assertIsNone(j.active)
        finally:
            self.shutdown(app)
        app = self.launch()
        try:
            j, reader = app.journal, app.narrator
            self.assertIsNone(j.active)
            self.assertEqual(j.picker.get(), "Dél")
            j.open_selected()
            self.assertEqual(reader.key, "1")
            self.assertFalse(j.keywords)
            self.assertTrue(j.activate("Észak"))
            self.assertTrue(reader.on_ship)
            self.assertIsNone(app.ship)
            self.assertEqual((app.index, app.turns), (0, 2))
            self.assertEqual(reader.mode, "normal")
            reader.undo()
            self.assertEqual(reader.key, "2")
        finally:
            self.shutdown(app)
