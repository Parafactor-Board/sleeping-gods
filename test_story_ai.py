import json
import os
import unittest
from unittest.mock import patch

from PIL import Image

import story_ai
from story_book import parts
from story_markup import format_rows
from story_ocr import columns, markup


def response(page, body):
    value = {"oldal": page, "szoveg": body, "bizonytalan": [{"hely": "Jobb", "ok": "Szám"}]}
    return {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(value)}]}]}


class ProofreadingTests(unittest.TestCase):
    def setUp(self):
        self.scan = Image.new("RGB", (200, 300), "white")
        self.scan.info["comment"] = "private metadata"

    @patch("story_ai.http.client.HTTPSConnection")
    @patch("story_ai.request")
    @patch("story_ai.key_store.load", return_value="test-credential")
    def test_saved_key_is_only_used_in_authorization_header(self, load, request, connection):
        request.return_value = response(34, "# 41\nJavítás")
        with patch.dict(os.environ, OPENAI_API_KEY="fallback"):
            value = story_ai.proofread(self.scan, (34, "Átirat"), lambda: False, model="gpt-5.4-mini")
        self.assertEqual(value, ("# 41\nJavítás", ["Jobb: Szám"]))
        load.assert_called_once_with()
        self.assertEqual(connection.call_args.args, ("api.openai.com",))
        _, path, headers, raw = request.call_args.args
        self.assertEqual(path, "/v1/responses")
        self.assertEqual(headers["Authorization"], "Bearer test-credential")
        self.assertNotIn(b"test-credential", raw)
        payload = json.loads(raw)
        self.assertEqual(payload["model"], "gpt-5.4-mini")
        self.assertIs(payload["store"], False)
        self.assertIn("nyomtatott", payload["instructions"])
        item, = payload["input"]
        draft, scan = item["content"]
        self.assertEqual(json.loads(draft["text"]), {"oldal": 34, "ocr": "Átirat"})
        self.assertTrue(scan["image_url"].startswith("data:image/jpeg;base64,"))
        self.assertIn("comment", self.scan.info)

    @patch("story_ai.request")
    @patch("story_ai.key_store.load", return_value="")
    def test_cancel_and_missing_key_never_send(self, load, request):
        self.assertEqual(story_ai.proofread(self.scan, (1, ""), lambda: True), (None, []))
        load.assert_not_called()
        with patch.dict(os.environ, OPENAI_API_KEY=""), self.assertRaises(ValueError):
            story_ai.proofread(self.scan, (1, ""), lambda: False)
        request.assert_not_called()

    def test_rates_follow_the_model_and_unknown_models_are_rejected(self):
        drafts = ["kötet" * 700]
        prices = [story_ai.estimate_usd(drafts, name) for name in ("gpt-4.1-mini", "gpt-5.4-mini", "gpt-5.4")]
        for low, medium, high in zip(*prices):
            self.assertLess(low, medium)
            self.assertAlmostEqual(high / medium, 15 / 4.5)
        with patch("story_ai.key_store.load") as load, self.assertRaises(ValueError):
            story_ai.proofread(self.scan, (1, "x"), lambda: False, model="unknown")
        load.assert_not_called()

    def test_invalid_or_mismatched_result_is_not_a_proposal(self):
        for data in (None, {}, response(3, "wrong page"), response(2, " "),
                     dict(response(2, "partial"), status="incomplete")):
            with self.assertRaises(ValueError):
                story_ai.parse_response(data, 2)

    def test_bottom_lines_finale_and_late_choices(self):
        scan = Image.new("L", (700, 1000), 255)
        scan.putpixel((210, 928), 0)
        scan.putpixel((210, 980), 80)
        left, _ = columns(scan)
        histogram = left.histogram()
        self.assertEqual(histogram[0], 1)
        self.assertEqual(histogram[80], 0)
        self.assertEqual(markup([{"x": 55, "y": 20, "h": 41, "t": "F12"}], self.scan.convert("L"), None),
                         "# F12")
        _, options = parts("F. Várj.\nG. Indulj.\nI. Lépj.\nO. Kutass.\n(Lapozz az F12-höz)")
        self.assertEqual(len(options), 4)
        self.assertEqual(options[-1], ("O. Kutass.", "(Lapozz az F12-höz)"))
        self.assertEqual(format_rows("O. Kutass.", "plain"), "Kutass.")
        with self.assertRaises(ValueError):
            format_rows("Egy\nI. Lépj.", "join")
