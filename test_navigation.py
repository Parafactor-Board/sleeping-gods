import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from atlas import Atlas, read_settings
from library import spread_indices
from map_locations import Location, circles, read_labels
from navigation import crossing, sea_route
from scan_tools import Page
from ship_model import bearing, ship_image, steam
from story_book import Book


class NavigationTests(unittest.TestCase):
    def test_steamer_turns_and_has_a_transparent_waterline(self):
        self.assertEqual([bearing(*p) for p in ((1, 0), (0, 1), (-1, 0), (0, -1))], [0, 90, 180, 270])
        for angle in range(0, 360, 45):
            image = ship_image(100, angle, True)
            self.assertEqual(image.mode, "RGBA")
            self.assertEqual(image.getpixel((0, 0))[3], 0)
            self.assertEqual(image.getpixel((86, 86))[3], 255)
        self.assertNotEqual(ship_image(100, 0, False), ship_image(100, 0, True))
        self.assertNotEqual(steam(100, 1, 0), steam(100, 1, 6))

    def test_number_circles_not_hazards_and_guarded_ocr(self):
        image = Image.new("RGB", (700, 760), "#308dac")
        draw = ImageDraw.Draw(image)
        draw.ellipse((284, 184, 316, 216), fill="#f8d790", outline="#a22a21", width=5)
        draw.rounded_rectangle((110, 401, 193, 434), 9, fill="#f8d790", outline="#a22a21", width=5)
        found = list(circles(image))
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0][0], 300/700, delta=.004)
        self.assertAlmostEqual(found[0][1], 200/760, delta=.004)
        labels = [Location("map", .5, .4, image.crop((225, 125, 369, 269))) for _ in range(3)]
        with patch("map_locations.recognize", return_value=[
                {"y": 18, "t": "88 116 88"}, {"y": 117, "t": "88188"}, {"y": 214, "t": "88 42"}]):
            read_labels(None, labels)
        self.assertEqual([p.number for p in labels], ["116", "1", ""])

    def test_ship_prefers_water_over_land(self):
        image = Image.new("RGB", (400, 300), "#3098ad")
        ImageDraw.Draw(image).rectangle((160, 110, 240, 190), fill="#166528")
        route = sea_route(image, (.1, .5), (.9, .5))
        self.assertEqual(route[0], (.1, .5))
        self.assertEqual(route[-1], (.9, .5))
        self.assertFalse(any(.42 < x < .58 and .38 < y < .62 for x, y in route))

    def test_crossing_uses_neighbors_not_file_order_or_missing_halves(self):
        pages = ["05.jpg", "16-17.jpg", "02.jpg", "04.jpg", "18-19.jpg", "03.jpg"]
        path = crossing(pages, spread_indices(pages), 4, 0)
        self.assertEqual([tile[3] for tile in path], [(4,), (1,), (2, 5), (3, 0)])
        self.assertEqual(crossing(pages, spread_indices(pages), 5, 2), [])
        for missing in ("16-17.jpg", "03.jpg", "04.jpg"):
            rest = [p for p in pages if p != missing]
            self.assertEqual(crossing(rest, spread_indices(rest), rest.index("18-19.jpg"), 0), [])

    def test_four_spread_crossing_zoom_trail_arrival_and_interruption(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_ROOT=folder, KERET_TABLE_SCREEN="{}"):
            root = Path(folder)
            maps = root / "maps"
            maps.mkdir()
            for name in ("02", "03", "04", "05", "16-17", "18-19"):
                size = (640 if "-" in name else 320, 340)
                Image.new("RGB", size, "#2789a0").save(maps / f"{name}.png")
            app = Atlas(root / "settings.json")
            try:
                app.update()
                helm = app.helm
                helm.index = {"157": [(app.pages[5], .55, .74)], "176": [(app.pages[3], .83, .56)]}
                app.rotate(1)
                self.assertEqual(helm.sail("157"), "")
                app.focus_ship(2.2)
                app.update_idletasks()
                self.assertEqual(helm.sail("176"), "")
                app.update_idletasks()
                chart = helm.chart
                self.assertIsNotNone(chart)
                self.assertLess(chart.phase, 0)
                self.assertAlmostEqual(chart.route[0][0], .55/2)
                self.assertAlmostEqual(chart.route[0][1], .74/3)
                self.assertAlmostEqual(chart.route[-1][0], .5 + (.5+.83/2)/2)
                self.assertAlmostEqual(chart.route[-1][1], (2+.56)/3)
                cells = {(int(x*2), int(y*3)) for x, y in chart.route}
                self.assertEqual(cells, {(0, 0), (0, 1), (0, 2), (1, 2)})
                self.assertEqual(read_settings(app.settings)[1:], (2, [3, .83, .56], 1))

                def advance(seconds):
                    app.after_cancel(helm.timer)
                    with patch("navigation.time.monotonic", return_value=helm.started + seconds):
                        helm.tick()
                    app.update_idletasks()

                advance(3)
                self.assertEqual(chart.phase, 0)
                self.assertGreater(len(helm.trail), 2)
                self.assertTrue(app.canvas.find_withtag("ship"))
                self.assertTrue(app.preview.find_withtag("ship"))
                advance(12)
                self.assertIsNone(helm.chart)
                self.assertIsNone(helm.timer)
                self.assertAlmostEqual(app.zoom, 2.2)
                self.assertEqual(app.ship, [3, .83, .56])
                self.assertEqual(helm.sail("157"), "")
                self.assertIsNotNone(helm.chart)
                app.rotate(1)
                self.assertIsNone(helm.chart)
                self.assertIsNone(helm.timer)
                self.assertEqual(app.ship_point(), (.55, .74))
                with patch("navigation.chart_tile", side_effect=OSError):
                    self.assertEqual(helm.sail("176"), "")
                self.assertIsNone(helm.chart)
                self.assertEqual(helm.route[-1], app.ship_point())
            finally:
                for job in app.tk.call("after", "info"):
                    app.tk.call("after", "cancel", job)
                app.destroy()

    def test_ship_keypad_controls_map_and_story_jump_does_not(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_ROOT=folder, KERET_TABLE_SCREEN="{}"):
            root = Path(folder)
            maps = root / "maps"
            maps.mkdir()
            for number in ("02", "03", "08-09"):
                Image.new("RGB", (320, 340), "#2789a0").save(maps / f"{number}.png")
            book = Book(root)
            book.add(1, [Page(root / "test.png")], ["# 3\nTérj vissza a hajóra.\n# 4\nPart.\n# H1.3\nMásik ág."])
            app = Atlas(root / "settings.json")
            try:
                app.update()
                reader = app.narrator
                stage = reader.open_stage()
                app.ship = [0, .2, .4]
                app.rotate(1)
                app.hide_map()
                with patch("navigation.threading.Thread"):
                    stage.buttons[0].invoke()
                self.assertTrue(reader.on_ship)
                pad = stage.ship_pad
                for key in "3✓":
                    pad.keys[key].invoke()
                self.assertIsNotNone(reader.pending_trip)
                self.assertEqual(app.ship, [0, .2, .4])
                points = [Location(app.pages[i], .6, .35, None, key)
                          for i, key in ((1, "3"), (2, "4"), (2, "44"), (0, "7"), (1, "7"))]
                app.helm.results.put((app.helm.stop, points))
                reader.finish_trip(pad, "3")
                self.assertTrue(app.map_on.get())
                self.assertEqual(app.ship, [1, .6, .35])
                self.assertEqual(reader.key, "3")
                self.assertTrue(app.helm.trail)
                self.assertEqual(app.helm.route[-1], app.ship_point())
                self.assertTrue(app.ship_key[2])
                self.assertIsNotNone(app.helm.direction)
                app.after_cancel(app.helm.timer)
                app.helm.started -= 6
                app.helm.tick()
                app.update()
                self.assertFalse(app.ship_key[2])
                self.assertIsNotNone(app.ship_job)
                self.assertIn("image", [app.canvas.type(item) for item in app.canvas.find_withtag("ship")])
                self.assertAlmostEqual(app.zoom, 2.2)
                self.assertIsNone(app.helm.timer)
                reader.jump_to("4")
                self.assertEqual(app.ship, [1, .6, .35])
                reader.undo()
                stage.buttons[0].invoke()
                for key in "7✓":
                    reader.ship_pad.press(key)
                self.assertTrue(reader.on_ship)
                self.assertEqual(app.ship, [1, .6, .35])
                for key in "×44✓":
                    reader.ship_pad.press(key)
                self.assertTrue(reader.on_ship)
                self.assertIn("44", stage.ship_pad.note.cget("text"))
                self.assertEqual(app.spread, (2,))
                self.assertEqual(read_settings(app.settings)[1:], (2, [2, .6, .35], 1))
                app.clear_ship()
                self.assertIsNone(app.helm.timer)
                app.update()
                self.assertIsNone(app.ship_job)
                self.assertFalse(app.canvas.find_withtag("ship"))
                book.pin(app.pages[0], "4", .4, .7)
                for key in "4✓":
                    stage.ship_pad.press(key)
                self.assertEqual(app.ship, [0, .4, .7])
                self.assertEqual(reader.key, "4")
                reader.board_ship()
                for key in "H1.3✓":
                    stage.ship_pad.press(key)
                self.assertEqual(reader.key, "H1.3")
                self.assertEqual(app.ship, [0, .4, .7])
            finally:
                for job in app.tk.call("after", "info"):
                    app.tk.call("after", "cancel", job)
                app.destroy()
