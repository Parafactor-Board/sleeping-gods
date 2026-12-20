"""Sound controls for the companion. The player window does not need to be open."""

import json
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageOps, ImageTk

from library import text
from soundscape import Mix, Player, map_mood, story_mood
from story_art import DEEP, GOLD, PAPER, SEA, TEAL, forest_trail, horizon


MODES = {
    "auto": text("Automatikus", "Automatic"),
    "sea": text("Tenger", "Sea"),
    "forest": text("Erdő", "Forest"),
    "storm": text("Vihar", "Storm"),
    "mystery": text("Rejtély", "Mystery"),
    "battle": text("Harc", "Battle"),
}
SCENES = {
    "sea": (text("Nyílt tenger", "Open sea"), text("Hullámzás, sirályok és a hajó recsegése", "Waves, gulls and creaking timbers"), None),
    "forest": (text("Erdei ösvény", "Forest trail"), text("Lombzizegés, madárdal és harkálykopogás", "Leaves, birdsong and a woodpecker"), None),
    "storm": (text("Közelgő vihar", "Gathering storm"), text("Szél, eső és távoli mennydörgés", "Wind, rain and distant thunder"), "#273c63"),
    "mystery": (text("Ősi titkok", "Ancient secrets"), text("Visszhangzó vízcseppek és halk dallamok", "Echoing drops and soft melodies"), "#432858"),
    "battle": (text("Ütközet", "Battle"), text("Lüktető dobok és feszült vonósok", "Pulsing drums and tense strings"), "#922f20"),
}


def preferences(path):
    try:
        raw = json.loads(path.read_text(encoding="utf-8")).get("soundscape", {})
    except (OSError, ValueError, AttributeError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    options = dict(mode="auto", music=35, nature=55, duck=True)
    if isinstance(raw.get("mode"), str) and raw["mode"] in MODES:
        options["mode"] = raw["mode"]
    for name in ("music", "nature"):
        if type(raw.get(name)) is int and 0 <= raw[name] <= 100:
            options[name] = raw[name]
    options["duck"] = raw.get("duck") is not False
    return options


class SoundPanel(ctk.CTkFrame):
    def __init__(self, parent, settings, save):
        super().__init__(parent, fg_color=DEEP, corner_radius=10)
        self.options = preferences(settings)
        self.save = save
        self.player = self.poll_job = None
        self.speech = False
        self.map_scene = "sea"
        self.story_scene = None
        self.banner_key = None
        self.banner = tk.Canvas(self, bg=DEEP, height=130, highlightthickness=0)
        self.banner.pack(fill="both", expand=True, padx=12, pady=(12, 0))
        self.banner.bind("<Configure>", self.paint)
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=20, pady=12)
        self.play = ctk.CTkButton(bar, text=text("Lejátszás", "Play"), width=122, height=34,
                                  fg_color=GOLD, text_color=DEEP, hover_color="#ffda96",
                                  font=("Segoe UI", 15, "bold"), command=self.toggle)
        self.play.pack(side="right", padx=(10, 0))
        self.status = ctk.CTkLabel(bar, text="", text_color=PAPER, anchor="w", justify="left",
                                   font=("Segoe UI", 14), wraplength=410)
        self.status.pack(side="left", fill="x", expand=True)
        self.selector = ctk.CTkSegmentedButton(
            self, values=list(MODES.values()), height=34, fg_color=SEA, text_color=PAPER,
            selected_color="#23766f", selected_hover_color="#28867d", unselected_color=SEA,
            unselected_hover_color=TEAL, command=self.select)
        self.selector.pack(fill="x", padx=20)
        self.selector.set(MODES[self.options["mode"]])
        levels = ctk.CTkFrame(self, fg_color=SEA, corner_radius=10)
        levels.pack(fill="x", padx=20, pady=14)
        levels.columnconfigure(1, weight=1)
        self.sliders = {}
        self.percent = {}
        for row, (name, label) in enumerate((("music", text("Zene", "Music")),
                                             ("nature", text("Környezeti hangok", "Ambience")))):
            ctk.CTkLabel(levels, text=label, text_color=PAPER, font=("Segoe UI", 15)).grid(
                row=row, column=0, sticky="w", padx=16, pady=8)
            slider = ctk.CTkSlider(levels, from_=0, to=100, number_of_steps=100, fg_color="#28555a",
                                   progress_color="#60b3a4", button_color=GOLD, button_hover_color="#ffda96",
                                   command=lambda value, k=name: self.change_level(k, value))
            slider.set(self.options[name])
            slider.grid(row=row, column=1, sticky="ew", padx=6)
            slider.bind("<ButtonRelease-1>", lambda _: self.save(), add="+")
            self.sliders[name] = slider
            self.percent[name] = ctk.CTkLabel(levels, text=f"{self.options[name]}%", width=48,
                                              anchor="e", text_color=GOLD, font=("Segoe UI", 14, "bold"))
            self.percent[name].grid(row=row, column=2, padx=(8, 16))
        self.duck = ctk.CTkCheckBox(self, text=text("Halkítás felolvasás közben", "Lower volume during narration"),
                                    text_color=PAPER, fg_color="#23766f", hover_color="#28867d",
                                    font=("Segoe UI", 15), command=self.change_duck)
        if self.options["duck"]:
            self.duck.select()
        self.duck.pack(anchor="w", padx=24, pady=(0, 18))
        self.refresh()

    def paint(self, _event=None):
        w, h = self.banner.winfo_width(), self.banner.winfo_height()
        if w < 16 or h < 16:
            return
        key = w, h, self.mix.scene
        if key == self.banner_key:
            return
        self.banner_key = key
        title, caption, tint = SCENES[self.mix.scene]
        source = forest_trail() if self.mix.scene == "forest" else horizon()
        image = ImageOps.fit(source, (w, h), centering=(.5, .65))
        if tint:
            image = Image.blend(image, Image.new("RGB", (w, h), tint), .43)
        shade = Image.new("L", (256, 1))
        shade.putdata([round(242 * min(1, max(0, (192-i)/112))) for i in range(256)])
        image.paste(DEEP, (0, 0, w, h), shade.resize((w, h)))
        self.photo = ImageTk.PhotoImage(image, master=self.banner)
        self.banner.delete("all")
        self.banner.create_image(0, 0, image=self.photo, anchor="nw")
        self.banner.create_text(22, h/2-18, text=title, font=("Georgia", -30, "bold"), fill=PAPER, anchor="w")
        self.banner.create_text(24, h/2+20, text=caption, font=("Segoe UI", -15), fill=GOLD, anchor="w")

    def map_changed(self, scene, point=None):
        self.map_scene = map_mood(scene, point)
        self.story_scene = None
        self.refresh()

    def passage(self, body, aboard):
        self.story_scene = "sea" if aboard else story_mood(body)
        self.refresh()

    def speaking(self, active):
        self.speech = active
        self.refresh()

    def select(self, label):
        self.options["mode"] = next(key for key, value in MODES.items() if value == label)
        self.refresh()
        self.save()

    def change_level(self, name, level):
        self.options[name] = round(level)
        self.percent[name].configure(text=f"{self.options[name]}%")
        self.refresh()

    def change_duck(self):
        self.options["duck"] = bool(self.duck.get())
        self.refresh()
        self.save()

    def refresh(self):
        opts = self.options
        scene = opts["mode"]
        source = text("Kézi választás", "Manual selection")
        if scene == "auto":
            scene = self.story_scene or self.map_scene
            source = (text("A történet alapján", "Following the story") if self.story_scene else
                      text("A térkép alapján", "Following the map"))
        self.mix = Mix(scene, opts["music"]/100, opts["nature"]/100, opts["duck"] and self.speech)
        self.paint()
        if self.player:
            self.player.mix = self.mix
            if self.mix.quiet:
                source += text("  ·  Halkítva", "  ·  Lowered")
            if not opts["music"] and not opts["nature"]:
                source = text("Mindkét hangerő nullán van.", "Both volumes are at zero.")
        self.status.configure(text=source)

    def toggle(self):
        if self.player:
            self.player.stopping.set()
            self.play.configure(state="disabled")
            return
        self.player = Player(self.mix)
        self.player.thread.start()
        self.play.configure(text=text("Leállítás", "Stop"))
        self.refresh()
        self.poll()

    def poll(self):
        if self.player.thread.is_alive():
            self.poll_job = self.after(120, self.poll)
            return
        error = self.player.error
        self.player = self.poll_job = None
        self.play.configure(text=text("Lejátszás", "Play"), state="normal")
        self.refresh()
        if error:
            self.status.configure(text=text("Nem indult el a hang: ", "Audio unavailable: ") + error[:100])

    def destroy(self):
        if self.poll_job is not None:
            self.after_cancel(self.poll_job)
        if self.player:
            self.player.stopping.set()
            self.player.thread.join(timeout=.5)
        super().destroy()
