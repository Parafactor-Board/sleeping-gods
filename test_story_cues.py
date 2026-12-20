import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atlas import Atlas
from campaign import Campaign
from scan_tools import Page
from story_book import Book, condition, spoken, spoken_rule
from story_cues import Requirement, highlights, requirement


class CueTests(unittest.TestCase):
    def test_keyword_forms_and_exact_matching(self):
        check = requirement("Ha rendelkezel az ÉJFÉLI\nFÉNY kulcsszóval, lapozz a 8.1-hez.")
        self.assertEqual(check, Requirement("keyword", "ÉJFÉLI FÉNY"))
        self.assertIn("Szerepel", check.hint([" Éjféli   fény "]))
        self.assertIn("Nincs bejegyezve", check.hint(["fény", "éjféli fények", "ejfeli feny"]))
        self.assertNotIn("Nincs bejegyezve", check.hint(None))
        self.assertTrue(requirement("Nem elérhető, amennyiben rendelkezel a KÖD\nkulcsszóval.").excluded)
        self.assertFalse(requirement("Ehhez a KÖD kulcsszó szükséges.").excluded)
        self.assertIsNone(requirement("Ha rendelkezel a FÉNY VAGY KÖD kulcsszóval, lapozz a 3-hoz."))
        self.assertIsNone(requirement("Úton vagy.\nA. Nézd meg!\nEhhez a KÖD kulcsszó szükséges."))

    def test_card_is_not_a_keyword_and_narrative_does_not_borrow_a_link(self):
        card = requirement("Ehhez sziikséged lesz a 12-es kalandkártyára.")
        self.assertEqual(card, Requirement("card", "12"))
        self.assertNotIn("Szerepel", card.hint(["12"]))
        self.assertIsNone(condition("Ha felkel a nap, útra kelsz.\nA. Tovább!\nLapozz a 2-höz."))
        self.assertIsNone(condition("Ha nincs más ötlet\n[könyv] Lapozz a 3-hoz."))
        self.assertEqual(spoken_rule("Ha nálad van,\nlapozz a H12.10-hez."),
                         "Ha nálad van, lapozz a H 12 pont 10-hez.")
        self.assertEqual(spoken("Sikerült. (Lapozz a 2-höz)"), "Sikerült.")

    def test_highlights_keep_the_printed_quantities(self):
        line = "Fizess ki 2 érmét. Szereztél I húst és 3 TP-t. Fejezd be a 12-es küldetést."
        self.assertEqual([(tag, line[a:b]) for tag, a, b in highlights(line)],
                         [("cost", "Fizess ki 2 érmét"), ("reward", "3 TP-t"),
                          ("quest", "Fejezd be a 12-es küldetést")])
        self.assertEqual(list(highlights("[könyv] Szereztél 5 érmét.")), [])
        self.assertEqual([t for t, _, _ in highlights("ERŐ 6")], ["trial"])
        self.assertEqual([t for t, _, _ in highlights("Szereztél 1 hajósérülést.")], ["cost"])

    def test_two_windows_live_update_without_replaying_or_revealing_the_next_gate(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_ROOT=folder, KERET_TABLE_SCREEN="{}"):
            root = Path(folder)
            book = Book(root)
            book.add(1, [Page(root / "test.png")], [
                "# 1\nHa rendelkezel a FÉNY kulcsszóval, lapozz a 2.1-hez.\n"
                "Ha nem rendelkezel a KÖD kulcsszóval, lapozz a 3-hoz.\n"
                "Vársz.\nA. Indulj!\nEhhez a SZÉL kulcsszó szükséges.\n(Lapozz a 3-hoz)\n"
                "# 2.1\nSzereztél 3 érmét.\n# 3\nA tavon."])
            app = Atlas(root / "settings.json")
            try:
                app.hide_map()
                reader, log = app.narrator, app.journal
                with patch("journal.simpledialog.askstring", return_value="Tavasz"):
                    log.create()
                stage = reader.open_stage()
                reader.open("1")
                app.update()
                self.assertNotIn("KÖD", stage.body.get("1.0", "end"))
                self.assertNotIn("SZÉL", reader.message)
                self.assertIn("Nincs bejegyezve", reader.hint)
                before = reader.state, reader.message, len(log.active.entries())
                with patch.object(reader, "stop") as stop, patch.object(reader, "read") as read:
                    stage.log_button.invoke()
                    stage.journal.word.insert(0, "Fény")
                    stage.journal.add_word.invoke()
                    stage.return_button.invoke()
                    read.assert_not_called()
                    stop.assert_not_called()
                for view in (reader, stage):
                    self.assertIn("Szerepel", view.body.get("1.0", "end"))
                self.assertEqual(before[:2], (reader.state, reader.message))
                self.assertEqual(before[2]+1, len(log.active.entries()))
                self.assertFalse(reader.history)
                self.assertTrue(log.activate("Tavasz"))
                self.assertIn("Szerepel", reader.hint)
                log.keyword("Fény")
                self.assertIn("Nincs bejegyezve", stage.body.get("1.0", "end"))
                stage.buttons[1].invoke()
                self.assertIn("KÖD", reader.hint)
                self.assertEqual(stage.buttons[0].cget("text"), "Nincs meg")
                stage.buttons[1].invoke()
                self.assertNotIn("SZÉL", stage.body.get("1.0", "end"))
                stage.buttons[0].invoke()
                self.assertIn("SZÉL", reader.hint)
                reader.undo()
                self.assertFalse(reader.hint)
                reader.undo()
                stage.buttons[0].invoke()
                self.assertEqual(reader.key, "3")
                self.assertFalse(Campaign.load(book, "Tavasz", [])[1]["keywords"])
            finally:
                for job in app.tk.call("after", "info"):
                    app.tk.call("after", "cancel", job)
                app.destroy()
