import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from atlas import Atlas, read_frame, read_settings
from displays import Monitor, TableSettings, launcher_table, map_area, visible_area
from library import deleted_pages, local_pages, missing_pages, restore_map, text, trash_map
from map_editor import MapEditor
from world import import_overview, regions
import rotation


class AtlasTests(unittest.TestCase):
    @staticmethod
    def close_atlas(app):
        # CustomTkinter schedules global DPI/theme checks that outlive a test window.
        for job in app.tk.call("after", "info"):
            app.tk.call("after", "cancel", job)
        app.destroy()

    def test_world_regions_use_printed_numbers(self):
        tiles = list(regions(["18-19.jpg", "02-03.jpg", "06.png", "08-09.jpg", "20-21.jpg"]))
        by_cell = {(col, row): (label, index) for col, row, width, label, index in tiles}
        self.assertEqual(by_cell[1, 0], ("18–19", 0))
        self.assertEqual(by_cell[1, 2], ("2–3", 1))
        self.assertEqual(by_cell[0, 3], ("6", 2))
        self.assertEqual(by_cell[.5, 3], ("7", None))
        self.assertEqual(by_cell[1, 3], ("8–9", 3))
        self.assertEqual(by_cell[2, 1], ("22–23", None))
        self.assertNotIn((0, 0), by_cell)
        self.assertNotIn((2, 0), by_cell)

    def test_inventory_counts_singles_spreads_and_duplicates(self):
        paths = ["02-03.jpg", "03.png", "05.webp", "06-09.jpg", "extra.jpg", "35.jpg"]
        self.assertEqual(missing_pages(paths, 2, 9), [4, 7, 8])
        self.assertEqual(missing_pages([], 4, 5), [4, 5])

    def test_separate_pages_share_one_region_and_ship_coordinates(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_TABLE_SCREEN="{}"):
            root = Path(folder)
            maps = root / "maps"
            maps.mkdir()
            for n in (2, 3, 4):
                page = Image.new("RGB", (600, 640), "teal")
                draw = ImageDraw.Draw(page)
                x = 586 if n % 2 == 0 else 14
                for y in range(10, 639, 17):
                    draw.ellipse((x-5, y-5, x+5, y+5), fill="black")
                page.save(maps / f"{n:02}.jpg")
                layer = maps / f"{n:02}"
                layer.mkdir()
                page.save(layer / "terrain.jpg")
                (layer / "scene.json").write_text("{}", encoding="utf-8")
            app = Atlas(root / "settings.json")
            try:
                app.update()
                self.assertIn((1, 2, 1, "2–3", 0), app.world.tiles)
                self.assertIn((2, 2, .5, "4", 2), app.world.tiles)
                self.assertEqual(app.counter.cget("text"), "1 / 2")
                self.assertEqual(app.image.size, (1200, 640))
                self.assertIsNotNone(app.scene)
                for x in (586, 614):
                    self.assertGreater(app.image.getpixel((x, 350))[1], 120)
                app.toggle_marker()
                app.place_ship(.75, .4)
                self.assertEqual(app.ship, [1, .5, .4])
                app.turn(1)
                self.assertEqual(app.index, 2)
                self.assertGreater(app.image.getpixel((586, 350))[1], 120)
                app.turn(-1)
                self.assertEqual(app.ship_point(), (.75, .4))
                app.style.set("scan")
                app.switch_view()
                app.update()
                self.assertIsNone(app.scene)
                self.assertTrue(app.canvas.find_withtag("ship"))
                self.assertEqual(app.image.size, (1200, 640))
                with Image.open(maps / "02.jpg") as original:
                    self.assertLess(original.getpixel((586, 350))[1], 20)
            finally:
                self.close_atlas(app)

    def test_map_trash_is_reversible_and_scoped(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            maps = root / "maps"
            maps.mkdir()
            source = root / "02-03.jpg"
            source.write_bytes(b"external")
            page = maps / source.name
            page.write_bytes(b"scan")
            layers = page.with_suffix("")
            layers.mkdir()
            for name in ("scene.json", "terrain.jpg", "marks.png"):
                (layers / name).write_bytes(b"layer")
            with self.assertRaises(ValueError):
                trash_map(maps, source)
            deleted = trash_map(maps, page)
            self.assertEqual(local_pages(maps), [])
            self.assertFalse(layers.exists())
            self.assertEqual(deleted_pages(maps), [deleted])
            page.write_bytes(b"new")
            with self.assertRaises(FileExistsError):
                restore_map(maps, deleted)
            self.assertEqual(page.read_bytes(), b"new")
            trash_map(maps, page)
            restore_map(maps, deleted)
            self.assertEqual(page.read_bytes(), b"scan")
            self.assertEqual((layers / "marks.png").read_bytes(), b"layer")
            self.assertEqual(source.read_bytes(), b"external")
            self.assertEqual(len(deleted_pages(maps)), 1)

    def test_map_editor_cancel_delete_and_restore(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_TABLE_SCREEN="{}"):
            root = Path(folder)
            maps = root / "maps"
            maps.mkdir()
            page = maps / "02-03.jpg"
            Image.new("RGB", (240, 120), "teal").save(page)
            app = Atlas(root / "settings.json")
            try:
                app.hide_map()
                app.place_ship(.2, .3)
                editor = MapEditor(app, maps)
                app.update()
                self.assertFalse(editor.show_world)
                self.assertIsNotNone(editor.image)
                editor.view.set(editor.overview)
                editor.select()
                app.update()
                self.assertIsNone(editor.world.photo)
                with patch("world.filedialog.askopenfilename", return_value="sheet.pdf"), \
                        patch("world.import_overview", return_value=Image.new("RGB", (480, 420))) as load:
                    editor.world.choose()
                load.assert_called_once_with("sheet.pdf", root / "world.jpg")
                self.assertIsNotNone(editor.world.photo)
                self.assertEqual(editor.selected, page)
                self.assertEqual(editor.items[1], 4)
                with patch("map_editor.messagebox.askyesno", return_value=False):
                    editor.change()
                self.assertTrue(page.exists())
                with patch("map_editor.messagebox.askyesno", return_value=True):
                    editor.change()
                self.assertEqual(editor.selected, 2)
                self.assertEqual(editor.action.cget("state"), "disabled")
                with patch("atlas.manage_maps", return_value=editor.changed):
                    app.edit_maps()
                    app.update()
                    self.assertIsNone(app.ship)
                    self.assertIsNone(app.image)
                    self.assertFalse(app.pages)
                    editor.trash.set(True)
                    editor.refresh()
                    editor.change()
                    app.edit_maps()
                self.assertEqual(app.pages, [str(page)])
                self.assertEqual(app.image.size, (240, 120))
                self.assertFalse(deleted_pages(maps))
                editor.destroy()
            finally:
                self.close_atlas(app)

    def test_map_preview_uses_repaired_layer_and_keeps_scan_as_fallback(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_TABLE_SCREEN="{}"):
            root = Path(folder)
            maps = root / "maps"
            layers = maps / "18-19"
            layers.mkdir(parents=True)
            scan = maps / "18-19.jpg"
            terrain = layers / "terrain.jpg"
            Image.new("RGB", (240, 120), "black").save(scan)
            Image.new("RGB", (240, 120), "white").save(terrain)
            (layers / "scene.json").write_text("{}", encoding="utf-8")
            app = Atlas(root / "settings.json")
            try:
                editor = MapEditor(app, maps)
                editor.select_row(editor.items.index(scan))
                app.update()
                self.assertEqual(editor.image.getpixel((120, 60)), (255, 255, 255))
                self.assertTrue(editor.layer.winfo_viewable())
                editor.layer.set(editor.scanned)
                editor.select()
                self.assertEqual(editor.image.getpixel((120, 60)), (0, 0, 0))
                self.assertEqual(editor.selected, scan)
                terrain.write_bytes(b"damaged")
                editor.layer.set(editor.processed)
                editor.select()
                self.assertEqual(editor.image.getpixel((120, 60)), (0, 0, 0))
                self.assertFalse(editor.layer.winfo_manager())
                editor.destroy()
            finally:
                self.close_atlas(app)

    def test_editor_world_links_files_missing_pages_and_extra_pages(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_TABLE_SCREEN="{}"):
            root = Path(folder)
            maps = root / "maps"
            maps.mkdir()
            Image.new("RGB", (810, 710), "white").save(root / "world.jpg")
            for name in ("02.jpg", "03.jpg", "04.jpg", "06-07.jpg", "20-21.jpg"):
                Image.new("RGB", (240, 120), "teal").save(maps / name)
            app = Atlas(root / "settings.json")
            try:
                app.hide_map()
                editor = MapEditor(app, maps)
                app.update()
                world = editor.world
                self.assertTrue(world.canvas.winfo_viewable())
                self.assertEqual(editor.last.get(), "29")
                self.assertEqual(editor.items[-1], 29)
                self.assertEqual(len(world.tiles), 15)  # 14 spreads, only 4–5 is incomplete.

                def tile(label):
                    return next(t for t in world.tiles if t[3] == label)

                def click(label, fraction=.5):
                    x, y, right, bottom = world.bounds(tile(label))
                    world.canvas.event_generate("<Button-1>", x=int(x+(right-x)*fraction), y=(y+bottom)//2)
                    app.update()

                self.assertEqual(tile("2–3")[:3], (1, 2, 1))
                click("2–3", .75)
                self.assertEqual(editor.selected, maps / "03.jpg")
                self.assertEqual(editor.listbox.curselection(), (1,))
                self.assertTrue(world.is_selected(tile("2–3")))
                click("2–3", .25)
                self.assertEqual(editor.selected, maps / "02.jpg")
                self.assertTrue(world.is_selected(tile("2–3")))
                click("5")
                self.assertEqual(editor.selected, 5)
                self.assertEqual(editor.action.cget("state"), "disabled")
                self.assertFalse(world.is_missing(tile("4")))
                self.assertTrue(world.is_missing(tile("5")))
                click("20–21")
                self.assertEqual(editor.selected, maps / "20-21.jpg")
                click("28–29", .75)
                self.assertEqual(editor.selected, 29)
                self.assertTrue(world.is_missing(tile("28–29")))
                self.assertEqual(editor.action.cget("state"), "disabled")
                editor.listbox.selection_clear(0, "end")
                editor.listbox.selection_set(0)
                editor.listbox.event_generate("<<ListboxSelect>>")
                app.update()
                self.assertTrue(world.is_selected(tile("2–3")))
                click("6–7")
                self.assertEqual(editor.selected, maps / "06-07.jpg")
                with patch("map_editor.messagebox.askyesno", return_value=True):
                    editor.change()
                self.assertEqual(editor.selected, 6)
                self.assertTrue(world.is_missing(tile("6–7")))
                editor.trash.set(True)
                editor.refresh()
                app.update()
                self.assertFalse(world.winfo_ismapped())
                self.assertIsNotNone(editor.image)
                editor.change()
                app.update()
                self.assertTrue(world.winfo_ismapped())
                self.assertFalse(world.is_missing(tile("6–7")))
                self.assertEqual(world.current, tile("6–7")[-1])
                editor.last.delete(0, "end")
                editor.last.insert(0, "7")
                editor.refresh()
                click("22–23")
                self.assertIsNone(editor.selected)
                self.assertEqual(editor.action.cget("state"), "disabled")
                editor.destroy()
            finally:
                self.close_atlas(app)

    def test_world_selection(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_ROOT=folder, KERET_TABLE_SCREEN="{}"):
            root = Path(folder)
            scan = Image.new("RGB", (1000, 700), "white")
            draw = ImageDraw.Draw(scan)
            for x in (130, 395, 660, 925):
                draw.line((x, 150, x, 699), fill="black", width=3)
            for y in (150, 290, 430, 570):
                draw.line((130, y, 925, y), fill="black", width=3)
            source = root / "sheet.png"
            scan.transpose(Image.Transpose.ROTATE_90).save(source)
            import_overview(source, root / "world.jpg")
            maps = root / "maps"
            maps.mkdir()
            for name in ("02-03.jpg", "18-19.jpg"):
                Image.new("RGB", (320, 180), "white").save(maps / name)
            with self.assertRaises(ValueError):
                import_overview(maps / "02-03.jpg", root / "world.jpg")

            app = Atlas(root / "settings.json")
            try:
                app.geometry("660x540")
                app.update()
                self.assertEqual(app.tabs.get(), text("Világtérkép", "World map"))
                world = app.world
                app.rotate(1)
                app.toggle_marker()
                app.place_ship(.5, .5)
                app.hide_map()

                def click(col, row):
                    world.canvas.event_generate("<Button-1>", x=int(world.left + (col + .5) * world.tw),
                                                y=int(world.top + (row + .5) * world.th))
                    app.update()

                click(1, 0)
                self.assertTrue(app.map_win.winfo_viewable())
                self.assertIn("18-19.jpg", app.map_win.title())
                self.assertEqual(read_settings(app.settings)[1:], (1, [0, .5, .5], 1))
                click(2, 1)  # Missing spread
                click(0, 0)  # Title
                self.assertEqual(app.index, 1)
                click(1, 2)
                self.assertEqual(world.current, 0)
                self.assertTrue(app.canvas.find_withtag("ship"))
            finally:
                self.close_atlas(app)

    def test_rotation(self):
        for turns in range(4):
            w, h = rotation.size(720, 540, turns)
            pos = rotation.point(90, 45, turns, 720, 540)
            self.assertEqual(rotation.point(*pos, -turns, w, h), (90, 45))
            viewport = (-200, 20, 1260, 500)
            turned = rotation.rect(viewport, turns, 720, 540)
            self.assertEqual(rotation.rect(turned, -turns, w, h), viewport)

    def test_launcher_changes(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_TABLE_SCREEN="{}"):
            config = Path(folder) / "core" / "config.json"
            config.parent.mkdir()
            table = {"device": "screen", "insets": {"left": 0.05, "bottom": 0.1}}
            config.write_text(json.dumps({"table_screen": table}), encoding="utf-8")
            settings = TableSettings(folder)
            self.assertEqual(settings.current(), table)
            config.write_text("{", encoding="utf-8")
            self.assertEqual(settings.current(), table)
            config.write_text('{"table_screen":null}', encoding="utf-8")
            os.utime(config, (100000, 100000))
            self.assertEqual(settings.current(), {})

    def test_table(self):
        area = (-1200, 0, 1200, 800)
        monitor = Monitor("table", area, area)
        with patch.dict(os.environ, KERET_TABLE_SCREEN='{"device":"table","connected":true,'
                        '"monitor":[-1200,0,1200,800],"visible":[-1200,40,1100,700]}'):
            self.assertEqual(visible_area(monitor, launcher_table()), (-1200, 40, 1100, 700))
        saved = {"device": "table", "connected": False, "insets": {"left": 0.05, "bottom": 0.1}}
        self.assertEqual(visible_area(monitor, saved), (-1140, 0, 1140, 720))
        self.assertEqual(visible_area(Monitor("other", area, area), saved), area)
        with patch.dict(os.environ, KERET_TABLE_SCREEN='{"device":'):
            self.assertEqual(launcher_table(), {})

    def test_fullscreen_area_stays_inside_calibration(self):
        area = (-1200, 40, 1100, 700)
        self.assertEqual(map_area(area, (100, 0, 100)), area)
        self.assertEqual(map_area(area, (80, 50, 50)), (-1090, 110, 880, 560))
        self.assertEqual(map_area(area, (50, 100, 0)), (-650, 40, 550, 350))
        self.assertEqual(map_area((0, 0, 101, 99), (25, 100, 100)), (76, 74, 25, 25))

    def test_fullscreen_map_size_and_position_are_independent_of_zoom_and_window(self):
        bounds = (0, 0, 1000, 700)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_ROOT=folder, KERET_TABLE_SCREEN="{}"), \
                patch("displays.monitors", return_value=[Monitor("test", bounds, bounds, True)]):
            root = Path(folder)
            settings = root / "settings.json"
            settings.write_text('{"fullscreen_map": [0, 110, false]}', encoding="utf-8")
            self.assertEqual(read_frame(settings), (100, 50, 50))
            (root / "maps").mkdir()
            Image.new("RGB", (320, 180), "teal").save(root / "maps" / "02-03.png")
            app = Atlas(settings)
            try:
                app.update()
                app.magnify(2)
                win = app.map_win
                before = win.winfo_width(), win.winfo_height()
                app.tabs.set(text("Térkép", "Map"))
                app.update()
                self.assertEqual(app.frame_controls[1][0].cget("state"), "disabled")
                for (slider, _), fraction in zip(app.frame_controls, (1/3, 1, 0)):
                    canvas = slider.winfo_children()[0]
                    canvas.event_generate("<Button-1>", x=round(canvas.winfo_width()*fraction), y=6)
                    canvas.event_generate("<ButtonRelease-1>")
                    app.update()
                self.assertEqual(read_frame(settings), (50, 100, 0))
                self.assertEqual((win.winfo_width(), win.winfo_height()), before)
                app.toggle_screen()
                app.update()
                self.assertEqual((win.winfo_width(), win.winfo_height()), (500, 350))
                self.assertEqual((win.winfo_x(), win.winfo_y()), (500, 0))
                app.adjust_frame(0, 80)
                app.update()
                self.assertEqual((win.winfo_width(), win.winfo_height()), (800, 560))
                self.assertEqual(app.zoom, 2)
                app.reset_frame()
                app.update()
                self.assertEqual((win.winfo_width(), win.winfo_height()), bounds[2:])
                self.assertEqual(read_frame(settings), (100, 50, 50))
                app.toggle_screen()
                app.update()
                self.assertEqual((win.winfo_width(), win.winfo_height()), before)
            finally:
                self.close_atlas(app)

    def test_page_and_ship(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, KERET_ROOT=folder, KERET_TABLE_SCREEN="{}"):
            settings = Path(folder) / "settings.json"
            settings.write_text("{", encoding="utf-8")
            paths = [str(Path(folder) / f"térkép {n}.png") for n in (10, 2)]
            for path in paths:
                Image.new("RGB", (600, 400), "teal").save(path)

            app = Atlas(settings)
            self.addCleanup(self.close_atlas, app)
            app.report_callback_exception = lambda kind, error, trace: self.fail(str(error))
            app.geometry("720x560")
            app.update()
            self.assertFalse(app.pages)
            self.assertIs(app.canvas.winfo_toplevel(), app.map_win)
            self.assertIs(app.preview.winfo_toplevel(), app)
            app.hide_map()
            app.update()
            self.assertFalse(app.map_win.winfo_viewable())
            self.assertTrue(app.winfo_viewable())
            app.map_on.set(True)
            app.toggle_map()
            app.update()
            self.assertTrue(app.map_win.winfo_viewable())
            with patch("atlas.filedialog.askopenfilenames", return_value=paths):
                app.choose()
            app.update()
            self.assertEqual(app.pages, paths[::-1])
            self.assertTrue(app.clear.winfo_ismapped())
            self.assertIsNotNone(app.photo)
            app.turn(-1)
            self.assertEqual(app.index, 0)
            app.turn(1)
            app.update()
            c = app.canvas
            x, y = c.winfo_width() // 2, c.winfo_height() // 2
            app.magnify(20, x, y)
            app.update()
            self.assertEqual(app.zoom, 12)
            self.assertEqual((app.photo.width(), app.photo.height()), (c.winfo_width(), c.winfo_height()))
            c.event_generate("<Button-1>", x=x, y=y)
            c.event_generate("<B1-Motion>", x=x - 50, y=y)
            c.event_generate("<ButtonRelease-1>", x=x - 50, y=y)
            app.toggle_marker()
            c.event_generate("<Button-1>", x=x - 50, y=y)
            app.update()
            pages, index, ship, angle = read_settings(settings)
            self.assertEqual(angle, 0)
            self.assertEqual((pages, index, ship[0]), (app.pages, 1, 1))
            self.assertAlmostEqual(ship[1], 0.5, delta=0.003)
            self.assertAlmostEqual(ship[2], 0.5, delta=0.003)
            app.turn(-1)
            self.assertEqual(read_settings(settings)[2], ship)

            with patch("atlas.filedialog.askopenfilenames", return_value=["missing.png"]), \
                    patch("atlas.messagebox.askyesno", return_value=True), patch("atlas.messagebox.showerror") as error:
                app.choose()
                error.assert_called_once()
            self.assertEqual(app.ship, ship)
            app.clear_ship()
            self.assertIsNone(read_settings(settings)[2])
            app.reset()
            app.rotate(1)
            app.update()
            self.assertGreater(app.photo.height(), app.photo.width())
            self.assertGreater(app.preview_photo.height(), app.preview_photo.width())
            app.toggle_marker()
            app.place_ship(0.25, 0.4)
            self.assertEqual(read_settings(settings)[2:], ([0, 0.4, 0.75], 1))
            app.rotate(-1)
            app.update()
            self.assertEqual(read_settings(settings)[2:], ([0, 0.4, 0.75], 0))
