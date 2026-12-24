import base64
import io
import json
import tempfile
import unittest
from email.parser import BytesParser
from email.policy import default
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageChops, ImageDraw

import image_ai
import key_store
from image_ai import local_ai, openai_edit, repair_spine
from library import local_pages, sync_pages
from living_map import artwork_for
from map_builder import CLOUD, Builder
from map_editor import MapManager
from scan_order import ScanOrder
from scan_tools import PageNumberError, assemble, build_map, group_scans, plan, read_pages, repair_gutter
from scene_detection import animation_layout
from stitch import stitch, suggest_pairs


class BuilderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.maps = self.root / "maps"
        self.inputs = [self.root / f"lap {n}.png" for n in (10, 9)]
        for path, color in zip(self.inputs, ("orange", "teal")):
            Image.new("RGB", (120, 140), color).save(path)

    def test_empty_install_offline_pair_and_no_overwrite(self):
        self.assertEqual(local_pages(self.maps), [])
        pages = read_pages(self.inputs)
        self.assertEqual(pages[0].path, self.inputs[1])
        dest, pair = plan(pages, True, 2, self.maps)[0]
        with patch("image_ai.request", side_effect=AssertionError("network")):
            build_map(dest, pair, False)
        self.assertEqual(local_pages(self.maps), [str(dest)])
        with Image.open(dest) as scan:
            self.assertEqual(scan.size, (240, 140))
            self.assertLess(scan.getpixel((50, 50))[0], 15)
        folder = artwork_for(dest)
        self.assertTrue(json.loads((folder / "scene.json").read_text())["water"])
        with self.assertRaises(FileExistsError):
            plan(pages, True, 2, self.maps)
        with self.assertRaises(ValueError):
            plan(pages[:1], True, 4, self.maps)

    def test_custom_page_numbers_follow_logical_pages(self):
        scans = list(range(8))
        pages = group_scans(scans, True)
        numbers = ["16", "17", "02", "3"]
        jobs = plan(pages, True, numbers, self.maps)
        self.assertEqual([(dest.name, batch) for dest, batch in jobs],
                         [("16-17.jpg", [(0, 1), (2, 3)]), ("02-03.jpg", [(4, 5), (6, 7)])])
        jobs = plan(pages, False, numbers, self.maps)
        self.assertEqual([dest.name for dest, _ in jobs], ["16.jpg", "17.jpg", "02.jpg", "03.jpg"])
        for invalid in ("0", "-1", "10000", "3.5", "002"):
            with self.subTest(invalid=invalid), self.assertRaises(PageNumberError) as error:
                plan(pages, True, [*numbers[:3], invalid], self.maps)
            self.assertEqual(error.exception.index, 3)
        with self.assertRaises(ValueError):
            plan(pages, False, numbers[:3], self.maps)
        self.maps.mkdir()
        (self.maps / "02-03.jpg").touch()
        with self.assertRaises(FileExistsError):
            plan(pages, True, numbers, self.maps)

    def test_skip_unnumbered_sheets_before_pairing(self):
        pages = group_scans(list(range(12)), True)
        numbers = ["", "2", "  ", "3", "6", ""]
        jobs = plan(pages, True, numbers, self.maps)
        self.assertEqual([(dest.name, batch) for dest, batch in jobs],
                         [("02-03.jpg", [pages[1], pages[3]]), ("06.jpg", [pages[4]])])
        self.assertEqual(plan(pages[:2], False, ["", "9"], self.maps), [(self.maps / "09.jpg", [pages[1]])])
        self.assertEqual(plan(pages[:2], True, ["2", ""], self.maps), [(self.maps / "02.jpg", [pages[0]])])
        self.assertEqual(plan(pages, True, [""] * len(pages), self.maps), [])
        for invalid in ("02", "abc"):
            with self.subTest(invalid=invalid), self.assertRaises(PageNumberError) as error:
                plan(pages, True, [*numbers[:-1], invalid], self.maps)
            self.assertEqual(error.exception.index, 5)

    def test_odd_start_keeps_the_correct_spreads(self):
        pages = group_scans(list(range(12)), True)
        jobs = plan(pages, True, 5, self.maps)
        self.assertEqual([(dest.name, batch) for dest, batch in jobs], [
            ("05.jpg", [(0, 1)]), ("06-07.jpg", [(2, 3), (4, 5)]),
            ("08-09.jpg", [(6, 7), (8, 9)]), ("10.jpg", [(10, 11)])])
        jobs = plan(pages[:3], True, [6, 9, 10], self.maps)
        self.assertEqual([dest.name for dest, _ in jobs], ["06.jpg", "09.jpg", "10.jpg"])

    def manager(self):
        manager = MapManager(self.maps)
        def close():
            for job in manager.tk.call("after", "info"):
                manager.tk.call("after", "cancel", job)
            manager.destroy()
        self.addCleanup(close)
        return manager

    def test_manager_opens_builder_and_refreshes_on_return(self):
        self.maps.mkdir()
        Image.new("RGB", (810, 710), "white").save(self.root / "world.jpg")
        manager = self.manager()
        manager.update()
        self.assertTrue(manager.world.winfo_viewable())
        self.assertFalse(any(isinstance(child, Builder) for child in manager.winfo_children()))
        manager.select_row(manager.items.index(10))
        manager.grab_set()
        opened = []

        def finish_import():
            dialog = manager.grab_current()
            if not isinstance(dialog, Builder):
                manager.after(20, finish_import)
                return
            opened.append((dialog.master, dialog.start.get()))
            Image.new("RGB", (240, 120), "teal").save(self.maps / "10-11.jpg")
            dialog.return_button.invoke()

        manager.after(20, finish_import)
        manager.create_button.invoke()
        manager.update()
        self.assertEqual(opened, [(manager, "10")])
        self.assertIs(manager.grab_current(), manager)
        self.assertTrue(manager.changed)
        self.assertEqual(manager.selected, self.maps / "10-11.jpg")
        tile = next(t for t in manager.world.tiles if t[3] == "10–11")
        self.assertTrue(manager.world.is_selected(tile))
        self.assertFalse(manager.world.is_missing(tile))

    @patch("map_builder.assemble", return_value=Image.new("RGB", (200, 100)))
    def test_number_fields_follow_preview_and_find_invalid_page(self, _assemble):
        app = Builder(self.manager(), self.maps)
        try:
            app.withdraw()
            app.pages = read_pages(self.inputs) * 3
            app.split.set(True)
            app.group_changed()
            self.assertTrue(app.pairs.get())
            self.assertEqual(len(app.numbers), 3)
            with patch("map_builder.threading.Thread") as worker:
                app.run()
                worker.assert_not_called()
            self.assertFalse(app.busy)
            app.step(1)
            self.assertEqual(app.run_button.cget("state"), "normal")
            self.assertEqual(app.number_fields[1][1].winfo_manager(), "")
            app.pairs.set(False)
            app.first()
            entry = app.number_fields[0][1]
            entry.insert(0, "2")
            app.step(1)
            entry.insert(0, "9")
            app.first()
            self.assertEqual(entry.get(), "2")
            app.numbers[2].set("bad")
            with patch("map_builder.threading.Thread") as worker:
                app.run()
                worker.assert_not_called()
            self.assertEqual(app.position, 2)
            entry.delete(0, "end")
            entry.insert(0, "4")
            app.pairs.set(True)
            app.first()
            self.assertEqual(entry.get(), "2")
            self.assertEqual(app.number_fields[1][1].winfo_manager(), "")
            app.split.set(False)
            app.group_changed()
            self.assertEqual(len(app.numbers), 6)
            app.split.set(True)
            app.group_changed()
            self.assertEqual([var.get() for var in app.numbers], ["2", "9", "4"])
            app.start.delete(0, "end")
            app.start.insert(0, "12")
            app.fill_numbers()
            self.assertEqual([var.get() for var in app.numbers], ["12", "13", "14"])
            self.assertEqual([field.get() for _, field in app.number_fields], ["12", "13"])
            app.start.delete(0, "end")
            app.start.insert(0, "5")
            app.fill_numbers()
            self.assertEqual(entry.get(), "5")
            self.assertEqual(app.number_fields[1][1].winfo_manager(), "")
            app.step(1)
            self.assertEqual([field.get() for _, field in app.number_fields], ["6", "7"])
            app.numbers[1].set("")
            with patch("map_builder.threading.Thread") as worker:
                app.run()
                worker.return_value.start.assert_called_once()
                jobs = worker.call_args.kwargs["args"][0]
                self.assertEqual([dest.name for dest, _ in jobs], ["05.jpg", "07.jpg"])
        finally:
            app.destroy()

    def test_keys_come_from_the_launcher_store(self):
        store = self.root / "services.json"
        with patch("key_store.STORE", store), patch.dict("os.environ", OPENAI_API_KEY=""):
            self.assertEqual(key_store.load(), "")
            for broken in ("{", "[]", json.dumps({"openai": "dummy"}), json.dumps({"openai": {"key": 5}}),
                           json.dumps({"openai": {"key": "two words"}}), json.dumps({"openai": {"key": "ékezet"}})):
                store.write_text(broken, encoding="utf-8")
                with self.subTest(broken=broken):
                    self.assertEqual(key_store.load(), "")
            store.write_text(json.dumps({"openai": {"key": " dummy-test "},
                                         "xtts": {"url": " http://10.0.0.5:8020 ", "key": ""}}), encoding="utf-8")
            self.assertEqual((key_store.load(), key_store.load("xtts")), ("dummy-test", ""))
            self.assertEqual(key_store.value("xtts", "url", "default"), "http://10.0.0.5:8020")
            self.assertEqual(key_store.value("azure", "region", "westeurope"), "westeurope")
            with patch.dict("os.environ", OPENAI_API_KEY=" from-env "):
                self.assertEqual(key_store.load(), "dummy-test")
                store.unlink()
                self.assertEqual((key_store.load(), key_store.load("elevenlabs")), ("from-env", ""))

    @patch("map_builder.assemble", return_value=Image.new("RGB", (200, 100)))
    def test_cloud_mode_takes_the_key_from_the_launcher(self, _assemble):
        store = self.root / "services.json"
        app = Builder(self.manager(), self.maps)
        try:
            app.withdraw()
            app.pages = read_pages(self.inputs)
            app.group_changed()
            app.fill_numbers()
            with patch("key_store.STORE", store), patch.dict("os.environ", OPENAI_API_KEY=""), \
                    patch("map_builder.messagebox") as box, patch("map_builder.threading.Thread") as worker:
                app.method.set(CLOUD)
                app.select_method(CLOUD)
                self.assertIn(key_store.WHERE, app.info.cget("text"))
                app.run()
                box.showerror.assert_called_once()
                box.askyesno.assert_not_called()
                store.write_text(json.dumps({"openai": {"key": "dummy-test"}}), encoding="utf-8")
                app.method_changed(CLOUD)
                self.assertNotIn(key_store.WHERE, app.info.cget("text"))
                self.assertNotIn("dummy-test", app.info.cget("text"))
                box.askyesno.return_value = False
                app.run()
                worker.assert_not_called()
                box.askyesno.return_value = True
                app.run()
                self.assertEqual(worker.call_args.kwargs["args"][2].keywords, {"key": "dummy-test"})
        finally:
            app.destroy()

    def test_failure_and_inserting_a_page(self):
        jobs = plan(read_pages(self.inputs), False, 6, self.maps)
        with self.assertRaises(RuntimeError):
            build_map(*jobs[0], False, transform=lambda _: self.fail_generation())
        self.assertEqual(local_pages(self.maps), [])
        build_map(*jobs[1], False)
        saved = local_pages(self.maps)
        build_map(*jobs[0], False)
        pages, index, ship = sync_pages(self.maps, saved, 0, [0, 0.2, 0.35])
        self.assertEqual((pages[index], ship), (saved[0], [1, 0.2, 0.35]))

    def test_gutter_repair_is_local_and_preserves_clean_spread(self):
        image = Image.new("RGB", (1024, 140), (32, 142, 156))
        original = image.tobytes()
        repair_gutter(image, 512)
        self.assertEqual(image.tobytes(), original)
        draw = ImageDraw.Draw(image)
        draw.rectangle((512, 0, 516, 139), fill=(14, 46, 54))
        draw.rectangle((512, 20, 514, 25), fill="black")
        draw.rectangle((509, 90, 511, 98), fill="#de2828")
        repair_gutter(image, 512)
        self.assertGreater(image.getpixel((512, 22))[1], 120)
        self.assertEqual(image.getpixel((510, 95)), (222, 40, 40))
        self.assertEqual(image.getpixel((600, 22)), (32, 142, 156))

    def test_gutter_balances_water_without_tinting_routes(self):
        image = Image.new("RGB", (1200, 180), (20, 120, 150))
        image.paste((30, 150, 170), (600, 0, 1200, 180))
        ImageDraw.Draw(image).ellipse((588, 80, 593, 85), fill="white")
        repair_gutter(image, 600)
        self.assertEqual(image.getpixel((599, 40)), image.getpixel((600, 40)))
        self.assertEqual(image.getpixel((590, 82)), (255, 255, 255))
        self.assertEqual(image.getpixel((650, 40)), (30, 150, 170))

    def test_binding_holes_on_both_sides_with_black_scanner_edge(self):
        image = Image.new("RGB", (1200, 640), "teal")
        draw = ImageDraw.Draw(image)
        draw.line((600, 0, 600, 639), fill="black")
        for x in (586, 614):
            for y in range(10, 639, 17):
                draw.ellipse((x-5, y-5, x+5, y+5), fill="#303030" if y == 350 else "black")
        draw.ellipse((620, 91, 628, 99), fill="black")
        repair_gutter(image, 600)
        for x in (586, 614):
            self.assertGreater(image.getpixel((x, 350))[1], 120)
        self.assertEqual(image.getpixel((624, 95)), (0, 0, 0))

    def test_three_pages_keep_the_first_spread_and_repair_the_last_sheet(self):
        image = Image.new("RGB", (600, 640), "teal")
        draw = ImageDraw.Draw(image)
        for y in range(10, 639, 17):
            draw.ellipse((581, y-5, 591, y+5), fill="black")
        path = self.root / "single.png"
        image.save(path)
        jobs = plan(read_pages([path] * 3), True, [2, 3, 4], self.maps)
        self.assertEqual([dest.name for dest, _ in jobs], ["02-03.jpg", "04.jpg"])
        self.assertEqual(len(jobs[0][1]), 2)
        self.assertEqual(assemble(jobs[1][1], False).getpixel((586, 350)), (0, 0, 0))
        build_map(*jobs[1], True, transform=lambda _: image.copy())
        for saved in (self.maps / "04.jpg", self.maps / "04/terrain.jpg"):
            with Image.open(saved) as result:
                self.assertGreater(result.getpixel((586, 350))[1], 120)

    def test_four_scans_make_one_numbered_spread(self):
        paths = []
        rng = np.random.default_rng(24)
        for width in (630, 750):
            page = Image.fromarray(rng.integers(0, 256, (500, width, 3), dtype=np.uint8))
            for box in ((0, 0, width - 200, 500), (230, 0, width, 500)):
                path = self.root / f"pass-{len(paths)}.png"
                page.crop(box).save(path)
                paths.append(path)
        scans = read_pages(paths[::-1])
        with self.assertRaises(ValueError):
            group_scans(scans[:-1], True)
        pages = group_scans(scans, True)
        jobs = plan(pages, True, 16, self.maps)
        self.assertEqual([dest.name for dest, _ in jobs], ["16-17.jpg"])
        preview = assemble(pages, True, 800)
        self.assertLessEqual(preview.width, 1280)
        self.assertAlmostEqual(preview.width / preview.height, 1380 / 500, places=2)
        edit = Mock(side_effect=lambda crop, mask: crop)
        build_map(*jobs[0], True, transform=edit, spine_repair=repair_spine)
        edit.assert_called_once()
        self.assertIn("mask", edit.call_args.kwargs)
        with Image.open(jobs[0][0]) as scan:
            self.assertEqual(scan.size, (1380, 500))

    def test_find_non_adjacent_and_reversed_passes_without_guessing_duplicates(self):
        rng = np.random.default_rng(607)
        a, b = [Image.fromarray(rng.integers(0, 256, (128, 150, 3), dtype=np.uint8)) for _ in range(2)]
        scans = [a.crop((40, 0, 150, 128)), b.crop((0, 0, 110, 128)),
                 Image.new("RGB", (110, 128), "teal"), a.crop((0, 0, 110, 128)), b.crop((40, 0, 150, 128))]
        self.assertEqual(suggest_pairs(scans), ([(3, 0), (1, 4)], [2]))
        self.assertEqual(suggest_pairs([scans[0], scans[0], scans[3]]), ([], [0, 1, 2]))

    def test_scan_order_swaps_passes_or_whole_pages_only_on_apply(self):
        app = Builder(self.manager(), self.maps)
        try:
            pages = read_pages(self.inputs) * 2
            dialog = ScanOrder(app, pages, True)
            with patch.object(dialog, "after"):
                for _ in pages:
                    dialog.load_next()
            dialog.pick(0)
            dialog.pick(3)
            self.assertEqual(dialog.order, [3, 1, 2, 0])
            dialog.whole.set(True)
            dialog.pick(1)
            dialog.pick(2)
            self.assertEqual(dialog.order, [2, 0, 3, 1])
            self.assertIsNone(dialog.result)
            dialog.accept()
            self.assertEqual(dialog.result, [pages[i] for i in (2, 0, 3, 1)])
        finally:
            app.destroy()

    def test_overlap_alignment_and_failure(self):
        page = Image.fromarray(np.random.default_rng(12).integers(0, 256, (1000, 1600, 3), dtype=np.uint8))
        left = page.crop((0, 0, 980, 980))
        right = page.crop((701, 17, 1600, 1000))
        joined = stitch(left, right)
        self.assertEqual(joined.size, (1600, 963))
        self.assertIsNone(ImageChops.difference(joined, page.crop((0, 17, 1600, 980))).getbbox())
        self.assertIsNone(ImageChops.difference(stitch(right, left), joined).getbbox())
        for a, b in ((left, Image.new("RGB", left.size, "teal")), (left, left)):
            with self.assertRaises(ValueError):
                stitch(a, b)

        rotated = right.rotate(.32, Image.Resampling.BICUBIC)
        corrected = stitch(left, rotated)
        self.assertLessEqual(abs(corrected.width - page.width), 1)
        # The outer half of the second scan should be level with the first again.
        expected = np.asarray(page.crop((1100, 117, 1500, 917)), dtype=float)
        actual = np.asarray(corrected.crop((1100, 100, 1500, 900)), dtype=float)
        self.assertLess(np.mean(abs(expected - actual)), 55)

        wide = page.crop((0, 0, 1320, 1000))
        skewed = page.crop((280, 0, 1600, 1000)).rotate(1.15, Image.Resampling.BICUBIC)
        corrected = stitch(wide, skewed)
        self.assertLessEqual(abs(corrected.width - page.width), 1)
        self.assertGreaterEqual(corrected.height, 998)

    def test_ai_is_limited_to_real_join_and_protects_print(self):
        scan = Image.new("RGB", (1200, 600), "teal")
        ImageDraw.Draw(scan).rectangle((490, 100, 498, 110), fill="#de2828")
        edit = Mock(side_effect=lambda crop, mask: Image.new("RGB", crop.size, "black"))
        result = repair_spine(scan, 490, edit)
        self.assertEqual(edit.call_args.args[0].size, (400, 600))
        self.assertEqual(result.getpixel((490, 300)), (0, 0, 0))
        self.assertEqual(result.getpixel((490, 105)), (222, 40, 40))
        self.assertEqual(result.getpixel((600, 300)), scan.getpixel((600, 300)))
        self.assertEqual(ImageChops.difference(scan, result).getbbox(), (466, 0, 514, 600))

    def test_ai_masks_use_backend_specific_polarity(self):
        scan = Image.new("RGB", (240, 400), "teal")
        mask = Image.new("L", scan.size)
        mask.paste(255, (110, 0, 130, 400))
        stream = io.BytesIO()
        scan.resize((1024, 1536)).save(stream, format="PNG")
        encoded = base64.b64encode(stream.getvalue()).decode("ascii")
        with patch("image_ai.request", return_value={"data": [{"b64_json": encoded}]}) as request:
            self.assertEqual(openai_edit(scan, "test", mask=mask).size, scan.size)
            _, _, headers, body = request.call_args.args
            header = f"Content-Type: {headers['Content-Type']}\r\n\r\n".encode()
            message = BytesParser(policy=default).parsebytes(header + body)
            fields = {p.get_param("name", header="content-disposition"): p for p in message.iter_parts()}
            self.assertEqual(fields["prompt"].get_content(), image_ai.SPINE_PROMPT)
            with Image.open(io.BytesIO(fields["mask"].get_content())) as stencil:
                self.assertEqual(stencil.size, (1024, 1536))
                self.assertEqual(stencil.getpixel((512, 768))[3], 0)
                self.assertEqual(stencil.getpixel((0, 768))[3], 255)
        with patch("image_ai.request", return_value={"images": [encoded]}) as request:
            local_ai(scan, mask=mask)
            payload = json.loads(request.call_args.args[3])
            with Image.open(io.BytesIO(base64.b64decode(payload["mask"]))) as stencil:
                self.assertEqual(stencil.size, (payload["width"], payload["height"]))
                self.assertEqual(stencil.getpixel((stencil.width // 2, 0)), 255)
                self.assertEqual(stencil.getpixel((0, 0)), 0)

    def test_weather_requires_matching_art_and_badge(self):
        image = Image.new("RGB", (1024, 580), (40, 145, 165))
        draw = ImageDraw.Draw(image)
        draw.ellipse((118, 105, 223, 155), fill=(14, 53, 90))
        draw.line((177, 173, 164, 198), fill="white", width=3)
        draw.ellipse((395, 229, 490, 288), fill="white")
        self.assertFalse(animation_layout(image)["weather"])
        for x, y in ((210, 150), (420, 285), (780, 460)):
            draw.rounded_rectangle((x, y, x+54, y+20), 7, fill="#f5c475")
        layout = animation_layout(image)
        self.assertEqual([r["kind"] for r in layout["weather"]], ["storm", "mist"])
        self.assertTrue(layout["weather"][0]["bolt"])
        self.assertFalse(layout["forests"])
        self.assertTrue(layout["water"])
        for x, y in layout["water"]:
            for region in layout["weather"]:
                u, v, w, h = region["bounds"]
                self.assertFalse(u <= x <= u+w and v <= y <= v+h)

    @staticmethod
    def fail_generation():
        raise RuntimeError("simulated failure")

    def test_openai_error_details_are_bounded_and_safe(self):
        for status, body, expected in (
            (400, b'{"error":{"code":"model_not_found","param":"model","message":"sk-test"}}',
             "HTTP 400, model_not_found, model"),
            (400, b'{"error":{"code":"billing_hard_limit_reached"}}', "billing_hard_limit_reached"),
            (401, b'{"error":{"code":"sk-test","param":"sk-test","message":"sk-test"}}', "HTTP 401"),
            (502, b"<html>sk-test</html>", "HTTP 502"),
        ):
            with self.subTest(status=status):
                connection = Mock()
                response = connection.getresponse.return_value
                response.status = status
                response.read.return_value = body
                with self.assertRaises(RuntimeError) as raised:
                    image_ai.request(connection, "/v1/images/edits", {}, b"")
                self.assertIn(expected, str(raised.exception))
                self.assertNotIn("sk-test", str(raised.exception))
                response.read.assert_called_once_with(16 * 1024)
                connection.request.assert_called_once()
                connection.close.assert_called_once()

    @patch.dict("os.environ", OPENAI_IMAGE_MODEL="")
    def test_optional_ai_uses_only_image_data(self):
        scan = Image.new("RGB", (240, 140), "teal")
        stream = io.BytesIO()
        scan.resize((1536, 1024)).save(stream, format="PNG")
        encoded = base64.b64encode(stream.getvalue()).decode("ascii")
        with patch("image_ai.request", return_value={"data": [{"b64_json": encoded}]}) as request:
            self.assertEqual(openai_edit(scan, "test-key").size, scan.size)
            conn, path, headers, body = request.call_args.args
            self.assertEqual((conn.host, path), ("api.openai.com", "/v1/images/edits"))
            self.assertEqual(headers["Authorization"], "Bearer test-key")
            self.assertNotIn(b"test-key", body)
            header = f"Content-Type: {headers['Content-Type']}\r\n\r\n".encode()
            message = BytesParser(policy=default).parsebytes(header + body)
            fields = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
            self.assertEqual(fields["model"].get_content(), "gpt-image-2.6-sunburst")
            self.assertNotIn("store", fields)
            self.assertEqual(fields["image[]"].get_filename(), "map.png")
            self.assertEqual(fields["image[]"].get_content_type(), "image/png")
            with Image.open(io.BytesIO(fields["image[]"].get_content())) as uploaded:
                self.assertEqual(uploaded.size, (1536, 1024))
                uploaded.verify()
        with patch("image_ai.request", return_value={"images": [encoded]}) as request:
            self.assertEqual(local_ai(scan).size, scan.size)
            conn, path, headers, body = request.call_args.args
            self.assertEqual((conn.host, conn.port, path), ("127.0.0.1", 7860, "/sdapi/v1/img2img"))
            self.assertNotIn("Authorization", headers)
            self.assertFalse(json.loads(body)["save_images"])
