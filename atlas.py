"""Local, image-based atlas for ParaFactor Board."""

import json
import math
import os
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

import customtkinter as ctk
from PIL import Image, ImageOps, ImageTk

import displays
import rotation
import ship_model
from journal import Journal
from library import SETTINGS, local_pages, page_order, printed_numbers, spread_indices, sync_pages, text
from living_map import LivingMap, artwork_for
from map_editor import manage_maps
from narrator import Narrator
from navigation import Helm
from scan_tools import join_images, repair_binding_edges
from scene_detection import animation_layout
from sound_panel import SoundPanel
from world import WorldMap

NAVY, GOLD = "#102532", "#ffd078"
DEFAULT_FRAME = (100, 50, 50)


def read_frame(path):
    try:
        frame = json.loads(path.read_text(encoding="utf-8"))["fullscreen_map"]
        if (isinstance(frame, list) and len(frame) == 3
                and all(type(n) is int and 0 <= n <= 100 for n in frame) and frame[0] >= 25):
            return tuple(frame)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return DEFAULT_FRAME


def read_settings(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        pages = data["pages"]
        if not isinstance(pages, list) or not all(isinstance(p, str) and p for p in pages):
            return [], 0, None, 0
        index = data["index"]
        if not isinstance(index, int) or not 0 <= index < len(pages):
            return [], 0, None, 0
        ship = data.get("ship")
        if not (isinstance(ship, list) and len(ship) == 3 and isinstance(ship[0], int)
                and 0 <= ship[0] < len(pages)
                and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in ship[1:])):
            ship = None
        angle = data.get("rotation", 0)
        turns = angle // 90 if type(angle) is int and angle in (0, 90, 180, 270) else 0
        return pages, index, ship, turns
    except (OSError, TypeError, ValueError, KeyError):
        return [], 0, None, 0


def section(parent, title, expand=False):
    outer = ctk.CTkFrame(parent, corner_radius=10)
    outer.pack(fill="both" if expand else "x", expand=expand, pady=(8, 0))
    ctk.CTkLabel(outer, text=title, font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=12, pady=(6, 0))
    inner = ctk.CTkFrame(outer, fg_color="transparent")
    inner.pack(fill="both", expand=True, padx=12, pady=(0, 10))
    return inner


class Atlas(ctk.CTk):
    def __init__(self, settings=SETTINGS):
        super().__init__()
        self.settings = settings
        self.name = text("Szunnyadó istenek", "Sleeping Gods")
        self.title(text("Útitárs – ", "Companion – ") + self.name)
        self.geometry("860x720")
        self.minsize(660, 540)
        self.pages, self.index, self.ship, self.turns = read_settings(settings)
        self.folder = settings.parent / "maps"
        self.pages, self.index, self.ship = sync_pages(self.folder, self.pages, self.index, self.ship)
        self.spreads, self.position, self.spread = [], 0, ()
        self.split_x = 1
        self.image = self.photo = self.drag = self.pending = None
        self.ship_job = self.ship_photo = self.steam_photo = self.ship_key = None
        self.artwork = self.scene = None
        self.digital = self.playing = self.show_marks = True
        self.placing = False
        self.zoom = 1
        self.cx = self.cy = 0.5
        self.table_settings = displays.TableSettings()
        self.table = {}
        self.monitors = {}
        self.device = None
        self.display_job = None
        self.window_size = (1040, 596)
        self.map_frame = read_frame(settings)
        self.map_on = tk.BooleanVar(self, True)
        self.full = tk.BooleanVar(self, False)
        self.trees = tk.BooleanVar(self, True)
        self.preview_key = self.preview_photo = None
        self.tabs = ctk.CTkTabview(self)
        self.tabs.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.control_tab = text("Vezérlés", "Controls")
        self.build_control(self.tabs.add(self.control_tab))
        world_tab = text("Világtérkép", "World map")
        self.world = WorldMap(self.tabs.add(world_tab), settings.parent / "world.jpg", self.select_region)
        self.world.pack(fill="both", expand=True, padx=6, pady=6)
        self.story_tab = text("Mesélő", "Narrator")
        self.helm = Helm(self)
        self.narrator = Narrator(self.tabs.add(self.story_tab), settings.parent, self.table_settings, helm=self.helm)
        self.narrator.pack(fill="both", expand=True, padx=8, pady=6)
        self.story_pins = []
        self.build_map(self.tabs.add(text("Térkép", "Map")))
        self.sound_tab = text("Hangulat", "Soundscape")
        self.sound = SoundPanel(self.tabs.add(self.sound_tab), settings, self.save)
        self.sound.pack(fill="both", expand=True, padx=6, pady=6)
        self.narrator.sound = self.sound
        self.log_tab = text("Hajónapló", "Ship's log")
        self.journal = Journal(self.tabs.add(self.log_tab), self)
        self.journal.pack(fill="both", expand=True, padx=6, pady=6)
        self.narrator.journal = self.journal

        self.map_win = tk.Toplevel(self)
        self.map_win.withdraw()
        self.map_win.title(text("Útitárs – Térkép", "Companion – Map"))
        self.map_win.protocol("WM_DELETE_WINDOW", self.hide_map)
        self.canvas = tk.Canvas(self.map_win, bg="#091922", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.redraw())
        self.canvas.bind("<MouseWheel>", lambda e: self.magnify(1.25 if e.delta > 0 else 0.8, e.x, e.y))
        self.canvas.bind("<Button-1>", self.press)
        self.canvas.bind("<Button-3>", self.bind_story)
        self.preview.bind("<Button-3>", self.bind_story)
        self.canvas.bind("<B1-Motion>", self.pan)
        self.canvas.bind("<ButtonRelease-1>", lambda e: setattr(self, "drag", None))
        self.canvas.bind("<Button-2>", lambda e: self.reset())
        self.canvas.bind("<Double-Button-1>", lambda e: self.toggle_screen())
        for window in (self, self.map_win):
            window.bind("<Control-o>", lambda e: self.choose())
            window.bind("<Left>", lambda e: self.map_key(e, self.turn, -1))
            window.bind("<Right>", lambda e: self.map_key(e, self.turn, 1))
            window.bind("<Key-r>", lambda e: self.map_key(e, self.rotate, 1))
            window.bind("<Key-R>", lambda e: self.map_key(e, self.rotate, -1))
            window.bind("<F11>", lambda e: self.toggle_screen())
            window.bind("<Escape>", self.escape)
        if self.pages:
            self.load_page()
            if self.world.available():
                self.tabs.set(world_tab)
        else:
            self.reset()
        self.watch_displays()
        self.lift()

    def map_key(self, event, action, step):
        if not isinstance(event.widget, (tk.Entry, tk.Text)):
            action(step)

    def build_control(self, parent):
        top = ctk.CTkFrame(parent, fg_color="transparent")
        top.pack(fill="x", padx=6)
        ctk.CTkCheckBox(top, text=text("Térkép ablak", "Map window"), variable=self.map_on,
                        command=self.toggle_map).pack(side="left")
        pinned = tk.BooleanVar(self, False)
        ctk.CTkCheckBox(top, text=text("Mindig felül", "Always on top"), variable=pinned,
                        command=lambda: self.attributes("-topmost", pinned.get())).pack(side="left", padx=16)
        self.destination = ctk.CTkLabel(top, text="")
        self.destination.pack(side="right")

        def button(row, title, action, width=120):
            widget = ctk.CTkButton(row, text=title, width=width, command=action)
            widget.pack(side="left", padx=(0, 6))
            return widget

        pages = section(parent, text("Atlasz", "Atlas"))
        self.previous = button(pages, "‹", lambda: self.turn(-1), 42)
        self.counter = ctk.CTkLabel(pages, text="", width=62)
        self.counter.pack(side="left", padx=(0, 6))
        self.next = button(pages, "›", lambda: self.turn(1), 42)
        self.filename = ctk.CTkLabel(pages, text="", anchor="w")
        button(pages, text("Képek megnyitása", "Open images"), self.choose, 145).pack(side="right")
        button(pages, text("Saját atlasz", "My atlas"), self.open_library).pack(side="right")
        self.filename.pack(side="left", fill="x", expand=True, padx=8)

        view = section(parent, text("Térkép előnézete", "Map preview"), expand=True)
        self.preview = tk.Canvas(view, bg="#091922", highlightthickness=0, width=1, height=1)
        self.preview.pack(fill="both", expand=True, pady=(2, 6))
        self.preview.bind("<Configure>", lambda e: self.draw_preview())
        self.preview.bind("<Button-1>", self.preview_press)
        self.preview.bind("<B1-Motion>", self.preview_press)
        self.preview.bind("<MouseWheel>", lambda e: self.magnify(1.25 if e.delta > 0 else 0.8))
        self.hint = ctk.CTkLabel(view, text="", anchor="w", justify="left", wraplength=570)
        self.hint.pack(fill="x")
        actions = ctk.CTkFrame(view, fg_color="transparent")
        actions.pack(fill="x", pady=(4, 0))
        self.marker = button(actions, "", self.toggle_marker, 142)
        self.clear = button(actions, text("Jelölő törlése", "Clear ship"), self.clear_ship)
        self.motion = button(actions, "", self.toggle_motion)
        self.labels = button(actions, "", self.toggle_labels, 140)
        tools = section(parent, text("Nagyítás és forgatás", "Zoom and rotation"))
        self.minus = button(tools, "−", lambda: self.magnify(0.8), 40)
        self.zoom_slider = ctk.CTkSlider(tools, from_=1, to=12, number_of_steps=110,
                                         command=lambda value: self.magnify(value / self.zoom))
        self.zoom_slider.pack(side="left", fill="x", expand=True, padx=8)
        self.plus = button(tools, "+", lambda: self.magnify(1.25), 40)
        self.percent = ctk.CTkLabel(tools, width=60)
        self.percent.pack(side="left", padx=6)
        self.fit = button(tools, text("Illesztés", "Fit"), self.reset, 78)
        self.ccw = button(tools, "↶", lambda: self.rotate(-1), 40)
        self.angle = ctk.CTkLabel(tools, text="", width=44)
        self.angle.pack(side="left", padx=(0, 6))
        self.cw = button(tools, "↷", lambda: self.rotate(1), 40)

    def build_map(self, parent):
        body = ctk.CTkScrollableFrame(parent, fg_color="transparent")
        body.pack(fill="both", expand=True)
        bar = ctk.CTkFrame(body, fg_color="transparent")
        bar.pack(fill="x")
        ctk.CTkCheckBox(bar, text=text("Térkép ablak", "Map window"), variable=self.map_on,
                        command=self.toggle_map).pack(side="left")
        ctk.CTkButton(bar, text=text("Térképek kezelése", "Manage maps"), command=self.edit_maps).pack(side="right")
        place = section(body, text("Megjelenítés", "Display"))
        for i, name in enumerate((text("Ablakban", "Windowed"), text("Teljes képernyőn", "Fullscreen"))):
            ctk.CTkRadioButton(place, text=name, variable=self.full, value=i,
                               command=self.place_map).grid(row=0, column=i, sticky="w", pady=5)
        self.monitor_label = ctk.CTkLabel(place, text=text("Monitor", "Display"))
        self.monitor_label.grid(row=1, column=0, sticky="w")
        self.monitor_cb = ctk.CTkOptionMenu(place, width=260, command=self.select_monitor)
        self.monitor_cb.grid(row=1, column=1, sticky="ew", padx=(0, 12), pady=6)
        place.columnconfigure(1, weight=1)
        self.table_note = ctk.CTkLabel(place, text="", wraplength=550, justify="left")
        self.table_note.grid(row=2, column=0, columnspan=3, sticky="w", pady=4)
        area = section(body, text("Térképterület teljes képernyőn", "Fullscreen map area"))
        area.columnconfigure(1, weight=1)
        self.frame_controls = []
        for row, label in enumerate((text("Méret", "Size"), text("Balra ↔ jobbra", "Left ↔ right"),
                                     text("Fel ↔ le", "Top ↔ bottom"))):
            ctk.CTkLabel(area, text=label).grid(row=row, column=0, sticky="w", pady=3)
            minimum = 25 if row == 0 else 0
            slider = ctk.CTkSlider(area, from_=minimum, to=100, number_of_steps=100-minimum,
                                   command=lambda value, i=row: self.adjust_frame(i, value))
            slider.grid(row=row, column=1, sticky="ew", padx=14)
            slider.bind("<ButtonRelease-1>", lambda event: self.save())
            value = ctk.CTkLabel(area, width=54, anchor="e")
            value.grid(row=row, column=2)
            self.frame_controls.append((slider, value))
        ctk.CTkButton(area, text=text("Alaphelyzet", "Reset"), width=110, command=self.reset_frame).grid(
            row=3, column=2, sticky="e", pady=(5, 0))
        self.frame_size = ctk.CTkLabel(area, text="", anchor="w")
        self.frame_size.grid(row=3, column=0, columnspan=2, sticky="w", pady=(5, 0))
        kind = section(body, text("Térkép típusa", "Map type"))
        self.style = tk.StringVar(self, "digital")
        self.styles = []
        for value, label in (("digital", text("Animált térkép", "Animated map")),
                             ("scan", text("Szkennelt térkép", "Scanned map"))):
            radio = ctk.CTkRadioButton(kind, text=label, variable=self.style, value=value, command=self.switch_view)
            radio.pack(anchor="w", pady=4)
            self.styles.append(radio)
        look = section(body, text("Kinézet", "Appearance"))
        self.sway = ctk.CTkCheckBox(look, text=text("Ringó lombkoronák", "Swaying trees"),
                                   variable=self.trees, command=self.redraw)
        self.sway.pack(anchor="w", pady=4)
        ctk.CTkLabel(body, text=text("F11 vagy dupla kattintás: teljes képernyő. Esc: vissza az ablakba.\n"
                                    "Görgő: nagyítás. Húzás: mozgatás. Középső egérgomb: illesztés.\n"
                                    "R: forgatás jobbra. Shift+R: forgatás balra.",
                                    "F11 or double-click: fullscreen. Esc: leave fullscreen.\n"
                                    "Wheel: zoom. Drag: pan. Middle button: fit.\n"
                                    "R: rotate right. Shift+R: rotate left."),
                     justify="left").pack(anchor="w", pady=12)

    def save(self, entry=None):
        data = {"pages": self.pages, "index": self.index, "ship": self.ship, "rotation": self.turns * 90,
                "soundscape": self.sound.options, "fullscreen_map": self.map_frame}
        tmp = self.settings.with_suffix(".tmp")
        try:
            self.settings.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.settings)
        except OSError as error:
            messagebox.showerror(text("Sikertelen mentés", "Save failed"), str(error), parent=self)
        self.journal.record(entry)

    def edit_maps(self):
        if not manage_maps(self, self.folder, on_overview=self.world.set_overview):
            return
        pages, index, ship = sync_pages(self.folder, self.pages, self.index, self.ship)
        if pages == self.pages:
            return
        self.helm.cancel()
        self.pages, self.index, self.ship = pages, index, ship
        if pages:
            self.load_page()
        else:
            if self.scene:
                self.scene.stop()
            self.spreads, self.position, self.spread = [], 0, ()
            self.split_x = 1
            self.scene = self.artwork = self.image = self.photo = self.drag = None
            self.preview_key = self.preview_photo = None
            self.placing = False
            self.filename.configure(text="")
            self.map_win.title(self.name)
            self.world.refresh([], None)
            self.sound.map_changed(None)
            self.reset()
        self.save()

    def open_library(self):
        pages = local_pages(self.folder)
        if not pages:
            messagebox.showinfo(self.name, text("Válaszd a „Térképek kezelése” → „Térképek készítése…” gombot.",
                                                "Choose “Manage maps” → “Create maps…”."), parent=self)
            return
        if self.pages and all(Path(p).parent == self.folder for p in self.pages):
            self.pages, self.index, self.ship = sync_pages(self.folder, self.pages, self.index, self.ship)
            self.load_page()
            self.save()
        else:
            self.open_pages(pages)

    def choose(self):
        paths = filedialog.askopenfilenames(
            parent=self, title=text("Válaszd ki az atlasz oldalait", "Select atlas pages"),
            filetypes=[(text("Térképképek", "Map images"), "*.jpg *.jpeg *.png *.webp")])
        if not paths:
            return
        self.open_pages(sorted((str(Path(p)) for p in paths), key=page_order))

    def open_pages(self, pages):
        if pages == self.pages:
            self.load_page()
            return
        if self.ship and not messagebox.askyesno(
                self.name, text("Az új atlasz törli a hajó mentett helyét. Folytatod?",
                                "Opening a new atlas clears the saved ship position. Continue?"), parent=self):
            return
        if self.load_page(pages):
            self.save()

    def read_sheet(self, path, paired):
        artwork = artwork_for(path)
        if artwork and self.digital:
            try:
                with Image.open(artwork / "terrain.jpg") as source:
                    image = source.convert("RGB")
                return image, artwork, None if paired else LivingMap(self.canvas, artwork)
            except (OSError, ValueError, TypeError, KeyError, Image.DecompressionBombError):
                artwork = None
        with Image.open(path) as source:
            ImageOps.exif_transpose(source, in_place=True)
            return source.convert("RGB"), artwork, None

    def load_page(self, new_pages=None, *, keep_view=False, destination=None):
        pages = new_pages or self.pages
        index = 0 if new_pages else self.index
        if destination is not None:
            index = destination
        spreads = spread_indices(pages)
        position = next(i for i, group in enumerate(spreads) if index in group)
        spread = spreads[position]
        path = Path(pages[spread[0]])
        name = path.name
        split_x = 1
        artwork = None
        scene = None
        try:
            image, artwork, scene = self.read_sheet(path, len(spread) == 2)
            if len(spread) == 2:
                other = Path(pages[spread[1]])
                name = f"{path.stem}–{other.stem}"
                right, right_artwork, _ = self.read_sheet(other, True)
                image, join = join_images(image, right)
                split_x = join / image.width
                artwork = artwork or right_artwork
                if artwork and self.digital:
                    scene = LivingMap(self.canvas, layout=animation_layout(image))
            elif len(printed_numbers(path)) == 1:
                repair_binding_edges(image)
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            if destination is not None:
                return False
            messagebox.showerror(text("Az oldal nem nyitható meg", "Cannot open page"),
                                 f"{name}\n\n{error}", parent=self)
            if new_pages:
                return False
            image = None
        self.helm.cancel()
        if new_pages:
            self.pages, self.ship = new_pages, None
        self.spreads, self.position, self.spread = spreads, position, spread
        self.index, self.split_x = spread[0], split_x
        self.story_pins = [(i, *pin) for i in spread for pin in self.narrator.book.pins(pages[i])]
        if self.scene:
            self.scene.stop()
        self.artwork, self.scene = artwork, scene
        self.image = image
        self.photo = self.drag = None
        self.placing = False
        self.filename.configure(text=name)
        self.map_win.title(f"{self.name} — {name}")
        self.world.refresh(self.pages, self.index)
        self.preview_key = None
        if keep_view:
            self.controls()
            self.redraw()
        else:
            point = self.ship_point() if self.ship and self.ship[0] in self.spread else None
            self.sound.map_changed(scene, point)
            self.reset()
        return True

    def switch_view(self):
        self.digital = self.style.get() == "digital"
        self.load_page(keep_view=True)

    def toggle_motion(self):
        self.playing = not self.playing
        self.controls()
        if self.playing:
            self.redraw()
        else:
            self.scene.stop()

    def toggle_labels(self):
        self.show_marks = not self.show_marks
        self.controls()
        self.redraw()

    def destroy(self):
        self.stop_ship()
        self.helm.stop.set()
        self.helm.cancel()
        self.narrator.sound = None
        if self.display_job is not None:
            self.after_cancel(self.display_job)
        if self.pending is not None:
            self.after_cancel(self.pending)
        if self.scene:
            self.scene.stop()
        super().destroy()

    def turn(self, step):
        position = self.position + step
        if 0 <= position < len(self.spreads):
            self.go_to(self.spreads[position][0])

    def go_to(self, index):
        if 0 <= index < len(self.pages):
            self.index = index
            self.load_page()
            self.save()

    def select_region(self, index):
        if index == self.index and self.image:
            self.reset()
        else:
            self.go_to(index)
        if not self.map_on.get():
            self.map_on.set(True)
            self.toggle_map()

    def watch_displays(self):
        table = self.table_settings.current()
        monitors = {m.device: m for m in displays.monitors()}
        if self.display_job is None or table != self.table or monitors != self.monitors:
            old_target = self.table.get("device") if self.table.get("device") in self.monitors else None
            self.table, self.monitors = table, monitors
            self.table_device = table.get("device")
            target = self.table_device if self.table_device in monitors else None
            if target != old_target or (self.device and self.device not in monitors):
                self.full.set(bool(target))
            self.fill_monitors()
            if self.narrator.stage and self.narrator.stage.full:
                self.narrator.stage.place_full()
        self.display_job = self.after(1000, self.watch_displays)

    def fill_monitors(self):
        available = self.table_device in self.monitors
        if available or self.device not in self.monitors:
            self.device = None
        self.choices = {text("Automatikus", "Automatic"): None}
        for m in self.monitors.values():
            suffix = text(" (elsődleges)", " (primary)") if m.primary else ""
            name = m.device.rsplit("\\", 1)[-1]
            self.choices[f"{name} · {m.bounds[2]}×{m.bounds[3]}{suffix}"] = m.device
        if available:
            self.monitor_label.grid_remove()
            self.monitor_cb.grid_remove()
            monitor = self.monitors[self.table_device]
            _, _, width, height = displays.visible_area(monitor, self.table)
            note = text("A főprogram asztali kijelzője: {}. Látható terület: {} × {} képpont.",
                        "Launcher table display: {}. Visible area: {} × {} pixels.").format(
                            monitor.device.rsplit("\\", 1)[-1], width, height)
        else:
            self.monitor_label.grid()
            self.monitor_cb.grid()
            self.monitor_cb.configure(values=list(self.choices))
            self.monitor_cb.set(next(label for label, device in self.choices.items() if device == self.device))
            if self.table_device:
                note = text("A főprogramban kiválasztott {} nem elérhető. Csatlakoztatáskor a térkép átkerül rá.",
                            "The selected {} is unavailable. The map will move to it when connected.").format(
                                self.table_device.rsplit("\\", 1)[-1])
            else:
                note = text("Az asztali kijelzőt a főprogramban állíthatod be.",
                            "Set the table display in the launcher.")
        self.table_note.configure(text=note)
        self.place_map()

    def select_monitor(self, label):
        self.device = self.choices[label]
        if not self.device:
            self.full.set(self.table_device in self.monitors)
        self.place_map()

    def map_monitor(self):
        return (self.monitors.get(self.table_device) or self.monitors.get(self.device)
                or next(iter(self.monitors.values()), None))

    def update_frame(self, *, resize=False):
        for i, (slider, label) in enumerate(self.frame_controls):
            value = self.map_frame[i]
            slider.set(value)
            slider.configure(state="disabled" if i and self.map_frame[0] == 100 else "normal")
            label.configure(text=f"{value}%")
        target = self.map_monitor()
        area = (displays.visible_area(target, self.table) if target else
                (0, 0, self.winfo_screenwidth(), self.winfo_screenheight()))
        x, y, w, h = displays.map_area(area, self.map_frame)
        self.frame_size.configure(text=text("Térképablak: {} × {} képpont", "Map window: {} × {} pixels").format(w, h))
        # While dragging, change only the geometry. Raising the map would cover the controls.
        if resize and self.full.get() and self.map_on.get():
            self.map_win.geometry(f"{w}x{h}+{x}+{y}")

    def adjust_frame(self, index, value):
        values = list(self.map_frame)
        values[index] = round(value)
        self.map_frame = tuple(values)
        self.update_frame(resize=True)

    def reset_frame(self):
        self.map_frame = DEFAULT_FRAME
        self.update_frame(resize=True)
        self.save()

    def place_map(self):
        self.update_frame()
        if not self.map_on.get():
            return
        target = self.map_monitor()
        win = self.map_win
        if win.winfo_viewable() and not win.overrideredirect() and win.state() == "normal":
            self.window_size = win.winfo_width(), win.winfo_height()
        displays.place(win, target, self.table, self.full.get(), self.window_size, frame=self.map_frame)
        win.deiconify()
        win.lift()
        label = next((name for name, device in self.choices.items() if target and device == target.device), "")
        self.destination.configure(text=label)
        self.redraw()

    def hide_map(self):
        self.map_on.set(False)
        self.toggle_map()

    def toggle_map(self):
        if self.map_on.get():
            self.place_map()
        else:
            self.stop_ship()
            self.map_win.withdraw()
            self.destination.configure(text=text("Térkép bezárva", "Map hidden"))
            if self.scene:
                self.scene.stop()

    def toggle_screen(self):
        self.full.set(not self.full.get())
        self.map_on.set(True)
        self.place_map()

    def escape(self, event):
        if self.placing:
            self.toggle_marker()
        elif self.full.get():
            self.toggle_screen()

    def controls(self):
        count = len(self.spreads)
        self.style.set("digital" if self.scene else "scan")
        for radio in self.styles:
            radio.configure(state="normal" if self.artwork else "disabled")
        state = "normal" if self.scene else "disabled"
        self.motion.configure(state=state, text=text("Szünet", "Pause") if self.playing
                              else text("Lejátszás", "Play"))
        self.labels.configure(state="normal" if self.scene and self.scene.marks else "disabled",
                              text=text("Jelek elrejtése", "Hide symbols") if self.show_marks
                              else text("Jelek mutatása", "Show symbols"))
        self.sway.configure(state="normal" if self.scene and self.scene.forests else "disabled")
        self.zoom_slider.set(self.zoom)
        self.percent.configure(text=f"{self.zoom:.0%}")
        self.angle.configure(text=f"{self.turns * 90}°")
        self.counter.configure(text=f"{self.position + 1} / {count}" if count else "–")
        for control, enabled in ((self.previous, self.position > 0), (self.next, self.position + 1 < count),
                                 (self.minus, self.zoom > 1), (self.plus, self.image and self.zoom < 12),
                                 (self.zoom_slider, self.image), (self.fit, self.image),
                                 (self.ccw, self.image), (self.cw, self.image),
                                 (self.marker, self.image), (self.clear, self.ship)):
            control.configure(state="normal" if enabled else "disabled")
        self.marker.configure(text=text("Mégse", "Cancel") if self.placing else text("Hajó elhelyezése", "Place ship"))
        self.preview.configure(cursor="crosshair" if self.placing else "hand2")
        self.canvas.configure(cursor="crosshair" if self.placing else "fleur" if self.zoom > 1 else "")
        if self.placing:
            hint = text("Kattints a hajó helyére az előnézeten vagy a térképen. Esc: mégse.",
                        "Click the preview or the map to place the ship. Esc: cancel.")
        elif self.image:
            hint = text("Nagyítás után az előnézeten húzva mozgathatod a térképet.",
                        "After zooming in, drag on the preview to pan the map.")
            if self.ship:
                numbers = printed_numbers(self.pages[self.ship[0]])
                label = "–".join(map(str, numbers)) or str(self.ship[0] + 1)
                hint += text("   ·   Hajó: {}. oldal", "   ·   Ship: page {}").format(label)
        else:
            hint = text("Térképek hozzáadása: Térképek kezelése → Térképek készítése…",
                        "Add maps: Manage maps → Create maps…")
        self.hint.configure(text=hint)

    def toggle_marker(self):
        if self.helm.chart:
            self.helm.cancel()
        self.placing = not self.placing
        self.controls()

    def clear_ship(self):
        self.helm.cancel()
        self.helm.arrival = None
        self.ship = None
        self.placing = False
        self.sound.map_changed(self.scene)
        self.save()
        self.controls()
        self.redraw()

    def reset(self):
        self.helm.cancel()
        self.zoom = 1
        self.cx = self.cy = 0.5
        self.controls()
        self.redraw()

    def rotate(self, steps):
        if not self.image:
            return
        self.helm.cancel()
        self.turns = (self.turns + steps) % 4
        self.cx, self.cy = rotation.point(self.cx, self.cy, steps)
        self.drag = None
        self.controls()
        self.redraw()
        self.save()

    def viewport(self):
        """Clamp the centre and return the on-screen bounds of the entire page."""
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        iw, ih = rotation.size(*self.image.size, self.turns)
        scale = min(w / iw, h / ih) * self.zoom
        width, height = iw * scale, ih * scale
        mx, my = min(0.5, w / (2 * width)), min(0.5, h / (2 * height))
        self.cx = min(1 - mx, max(mx, self.cx))
        self.cy = min(1 - my, max(my, self.cy))
        return w / 2 - self.cx * width, h / 2 - self.cy * height, width, height

    def magnify(self, factor, x=None, y=None):
        if not self.image:
            return
        self.helm.cancel()
        left, top, width, height = self.viewport()
        new = min(12, max(1, self.zoom * factor))
        if x is not None:
            # Keep the point under the pointer fixed as far as the page edges allow.
            self.cx += ((x - left) / width - self.cx) * (1 - self.zoom / new)
            self.cy += ((y - top) / height - self.cy) * (1 - self.zoom / new)
        self.zoom = new
        self.controls()
        self.redraw()

    def press(self, event):
        if not self.image:
            return
        if self.helm.chart:
            self.helm.cancel()
            return
        if self.helm.timer is not None:
            self.helm.cancel()
            self.redraw()
        left, top, width, height = self.viewport()
        x, y = (event.x - left) / width, (event.y - top) / height
        if self.placing:
            self.place_ship(x, y)
        elif not self.open_pin(x, y, width, height):
            self.drag = event.x, event.y

    def open_pin(self, x, y, width, height):
        for index, key, px, py in self.story_pins:
            px = px * self.split_x if index == self.index else self.split_x + px * (1-self.split_x)
            u, v = rotation.point(px, py, self.turns)
            if ((u-x)*width)**2 + ((v-y)*height)**2 <= 13**2:
                self.tabs.set(self.story_tab)
                self.lift()
                self.sound.map_changed(self.scene, (px, py))
                self.narrator.open(key)
                return True
        return False

    def bind_story(self, event):
        if not self.image:
            return
        if self.helm.chart:
            self.helm.cancel()
            return
        if event.widget is self.preview:
            if not self.preview_photo:
                return
            w, h = self.preview_photo.width(), self.preview_photo.height()
            left, top = self.preview.winfo_width()//2 - w//2, self.preview.winfo_height()//2 - h//2
        else:
            left, top, w, h = self.viewport()
        x, y = rotation.point((event.x-left)/w, (event.y-top)/h, -self.turns)
        if not (0 <= x <= 1 and 0 <= y <= 1):
            return
        point = x, y
        index = self.index
        if x > self.split_x:
            index, x = self.spread[1], (x-self.split_x)/(1-self.split_x)
        else:
            x /= self.split_x
        self.tabs.set(self.story_tab)
        self.lift()
        if not self.narrator.book.pages():
            self.narrator.home()
            return
        value = simpledialog.askstring(self.story_tab, text("Helyszín száma a térképen:", "Location number:"),
                                       parent=self)
        if not value:
            return
        key = value.strip().upper().replace(",", ".")
        book = self.narrator.book
        if book.story(key):
            book.pin(self.pages[index], key, x, y)
            self.sound.map_changed(self.scene, point)
            self.story_pins = [(i, *pin) for i in self.spread for pin in book.pins(self.pages[i])]
        self.narrator.open(key)

    def place_ship(self, x, y):
        if 0 <= x <= 1 and 0 <= y <= 1:
            self.helm.cancel()
            self.helm.arrival = None
            x, y = rotation.point(x, y, -self.turns)
            # Keep the saved marker relative to its sheet even if its mate is removed.
            if x > self.split_x:
                self.ship = [self.spread[1], (x - self.split_x) / (1 - self.split_x), y]
            else:
                self.ship = [self.index, x / self.split_x, y]
            self.sound.map_changed(self.scene, (x, y))
            self.toggle_marker()
            self.save()
            self.redraw()

    def ship_point(self):
        index, x, y = self.ship
        if index == self.index:
            return x * self.split_x, y
        return self.split_x + x * (1 - self.split_x), y

    def focus_ship(self, zoom):
        self.zoom = max(1, min(12, zoom))
        if self.ship and self.ship[0] in self.spread:
            self.cx, self.cy = rotation.point(*self.ship_point(), self.turns)
        self.redraw()

    def preview_press(self, event):
        if not self.image or not self.preview_photo:
            return
        if self.helm.chart:
            self.helm.cancel()
            return
        w, h = self.preview_photo.width(), self.preview_photo.height()
        x = (event.x - self.preview.winfo_width() // 2 + w // 2) / w
        y = (event.y - self.preview.winfo_height() // 2 + h // 2) / h
        if self.placing:
            self.place_ship(x, y)
        elif event.num == 1 and self.open_pin(x, y, w, h):
            return
        elif self.zoom > 1:
            self.helm.cancel()
            self.cx, self.cy = x, y
            self.redraw()

    def draw_preview(self):
        c = self.preview
        c.delete("all")
        x, y = c.winfo_width() // 2, c.winfo_height() // 2
        if not self.image:
            c.create_text(x, y, text=text("Nyiss meg egy térképképet.", "Open a map image."), fill="white")
            return
        chart = self.helm.chart
        image = chart.image if chart else self.image
        iw, ih = rotation.size(*image.size, self.turns)
        scale = min(c.winfo_width() / iw, c.winfo_height() / ih)
        w, h = max(1, round(image.width * scale)), max(1, round(image.height * scale))
        key = w, h, self.show_marks, self.turns, id(image)
        if self.preview_key != key:
            thumb = image.resize((w, h), Image.Resampling.LANCZOS, reducing_gap=2)
            if not chart and self.scene and self.scene.marks and self.show_marks:
                marks = self.scene.marks.resize((w, h), Image.Resampling.BILINEAR)
                thumb.paste(marks, mask=marks)
            self.preview_photo = ImageTk.PhotoImage(rotation.image(thumb, self.turns), master=c)
            self.preview_key = key
        w, h = rotation.size(w, h, self.turns)
        c.create_image(x, y, image=self.preview_photo)
        left, top = x - w // 2, y - h // 2
        if self.zoom > 1:
            _, _, width, height = self.viewport()
            dx = min(0.5, self.canvas.winfo_width() / (2 * width))
            dy = min(0.5, self.canvas.winfo_height() / (2 * height))
            c.create_rectangle(left + (self.cx - dx) * w, top + (self.cy - dy) * h,
                               left + (self.cx + dx) * w, top + (self.cy + dy) * h, outline=GOLD, width=2)
        self.draw_ship(preview=True)

    def pan(self, event):
        if self.drag and self.image and self.zoom > 1:
            _, _, width, height = self.viewport()
            self.cx += (self.drag[0] - event.x) / width
            self.cy += (self.drag[1] - event.y) / height
            self.drag = event.x, event.y
            self.redraw()

    def redraw(self):
        if self.pending is None:
            self.pending = self.after_idle(self.draw)

    def draw(self):
        self.pending = None
        self.stop_ship()
        self.draw_preview()
        if not self.map_on.get():
            return
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if not self.image:
            c.create_text(w / 2, h / 2 - 24, text=self.name, fill=GOLD, font=("Georgia", 26))
            prompt = text("A „Képek megnyitása” gombbal válaszd ki a saját térképedet.",
                          "Select your map with the Open images button.")
            c.create_text(w / 2, h / 2 + 26, text=prompt, fill="white", font=("Segoe UI", 13),
                          width=max(1, w - 40), justify="center")
            return
        chart = self.helm.chart
        if chart:
            # Temporary chart coordinates must never replace the saved sheet, pins or scene.
            if self.scene:
                self.scene.stop()
            view = chart.viewport(w, h, self.turns)
            left, top, width, height = rotation.rect(view, -self.turns, w, h)
            vw, vh = rotation.size(w, h, self.turns)
            sx, sy = chart.image.width / width, chart.image.height / height
            box = -left*sx, -top*sy, (vw-left)*sx, (vh-top)*sy
            terrain = chart.image.transform((vw, vh), Image.Transform.EXTENT, box,
                                            Image.Resampling.BILINEAR, fillcolor="#091922")
            self.photo = ImageTk.PhotoImage(rotation.image(terrain, self.turns), master=self)
            c.create_image(w/2, h/2, image=self.photo)
            self.draw_ship(preview=False)
            return
        view = self.viewport()
        # Crop in the original orientation, then rotate only the visible raster.
        left, top, width, height = rotation.rect(view, -self.turns, w, h)
        vw, vh = rotation.size(w, h, self.turns)
        iw, ih = self.image.size
        box = (max(0, -left * iw / width), max(0, -top * ih / height),
               min(iw, (vw - left) * iw / width), min(ih, (vh - top) * ih / height))
        size = max(1, round(min(vw, width))), max(1, round(min(vh, height)))
        terrain = self.image.resize(size, Image.Resampling.BILINEAR, box=box)
        self.photo = ImageTk.PhotoImage(rotation.image(terrain, self.turns), master=self)
        c.create_image(w / 2, h / 2, image=self.photo)
        if self.scene:
            self.scene.draw((left, top, width, height), terrain, box, self.show_marks, self.playing,
                            self.trees.get(), self.turns)
        self.draw_ship(preview=False)

    def draw_ship(self, preview=None):
        """Animate just the marker during a voyage, not the full scanned raster."""
        if preview is None:
            self.draw_ship(preview=True)
            self.draw_ship(preview=False)
            return
        c = self.preview if preview else self.canvas
        c.delete("ship")
        if not self.image or not self.ship or self.ship[0] not in self.spread:
            return
        if preview:
            if not self.preview_photo:
                return
            w, h = self.preview_photo.width(), self.preview_photo.height()
            left, top = c.winfo_width()//2 - w//2, c.winfo_height()//2 - h//2
        else:
            self.stop_ship()
            if not self.map_on.get():
                return
            if self.helm.chart:
                left, top, w, h = self.helm.chart.viewport(c.winfo_width(), c.winfo_height(), self.turns)
            else:
                left, top, w, h = self.viewport()

        def screen(point):
            sx, sy = rotation.point(*point, self.turns)
            return left + sx*w, top + sy*h

        trail = self.helm.trail
        x, y = screen(trail[-1] if trail else self.ship_point())
        if self.helm.chart:
            tx, ty = screen(self.helm.route[-1])
            radius = 6 if preview else max(10, (w if self.turns % 2 else h)*self.helm.chart.arrival[0][3]*.028)
            c.create_oval(tx-radius, ty-radius, tx+radius, ty+radius, outline=NAVY, width=4, tags="ship")
            c.create_oval(tx-radius, ty-radius, tx+radius, ty+radius, outline=GOLD, width=2, tags="ship")
        if trail:
            c.create_line([screen(point) for point in trail], fill=GOLD, width=2, dash=(5, 6),
                          smooth=True, tags="ship")
        if preview:
            c.create_oval(x-9, y-9, x+9, y+9, fill=NAVY, outline=GOLD, width=2, tags="ship")
            c.create_text(x, y, text="⚓", fill=GOLD, font=("Segoe UI Symbol", 10), tags="ship")
            return

        length = max(64, min(180, round(min(c.winfo_width(), c.winfo_height())*.17)))
        if self.helm.chart:
            length = round(length * (.64 + .36*abs(self.helm.chart.phase)))
        arrived = self.helm.arrival == tuple(self.ship)
        angle = 335
        if arrived and self.helm.direction:
            dx, dy = rotation.point(*self.helm.direction, self.turns, 0, 0)
            angle = ship_model.bearing(dx*w, dy*h)
        if arrived and not trail:
            # Offset the hull, not the stored coordinates, so the printed number stays visible.
            radius = min(90, min(w, h)*.023)
            below = y + radius + length < c.winfo_height()
            offset = radius + length*.67 if below else -radius - length*.37
            c.create_line(x, y+(radius if below else -radius), x, y+offset, fill=GOLD, width=2, tags="ship")
            y += offset
        key = length, angle, bool(trail)
        if self.ship_key != key:
            self.ship_photo = ImageTk.PhotoImage(ship_model.ship_image(*key), master=c)
            self.ship_key = key
        now = time.monotonic() if self.playing else 0
        y += length*.016*math.sin(now*2.6)
        c.create_image(x, y, image=self.ship_photo, tags="ship")
        sx, sy = ship_model.chimney(length, angle)
        plume = ship_model.steam(length, round(math.cos(math.radians(angle))*2)/2, int(now*10)%12)
        self.steam_photo = ImageTk.PhotoImage(plume, master=c)
        c.create_image(x+sx, y+sy, image=self.steam_photo, tags="ship")
        if self.playing and not trail:
            self.ship_job = self.after(100, self.idle_ship)

    def idle_ship(self):
        self.ship_job = None
        self.draw_ship(preview=False)

    def stop_ship(self):
        if self.ship_job is not None:
            self.after_cancel(self.ship_job)
            self.ship_job = None


if __name__ == "__main__":
    if os.name == "nt":
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ParaFactor.SleepingGods.Utitars")
    ctk.set_appearance_mode("dark")
    Atlas().mainloop()
