"""Non-modal player display. All navigation and playback belong to the reader."""

import re
import tkinter as tk
from tkinter import ttk

from PIL import ImageTk

import displays
import story_art as art
from journal import Journal
from library import text
from story_book import FAILURE, NUMBER, SUCCESS
from story_cues import highlights
from story_icons import SUMMARY


def fill_passage(widget, body, title="", hint=""):
    """Use the same visible text and recap boundaries in both windows."""
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    if title:
        widget.insert("end", title + "\n\n", "choice")
    in_summary = False
    for i, line in enumerate(body.splitlines()):
        if line.startswith(SUMMARY):
            prefix = " " if in_summary else ("\n" if i else "") + text("Összefoglaló: ", "Recap: ")
            widget.insert("end", prefix + line[len(SUMMARY):], "summary")
            in_summary = True
        else:
            if i:
                widget.insert("end", "\n", ())
            offset = 0
            for kind, start, end in highlights(line):
                widget.insert("end", line[offset:start], ())
                widget.insert("end", line[start:end], kind)
                offset = end
            widget.insert("end", line[offset:], ())
            in_summary = False
    if hint:
        widget.insert("end", "\n\n", ())
        widget.insert("end", hint, "hint")
    widget.yview_moveto(0)
    widget.configure(state="disabled")


class JumpPad(tk.Frame):
    """Stay inside the invoking window, including a calibrated fullscreen player display."""

    def __init__(self, parent, navigate, *, area=None, prompt=""):
        self.inline = area is not None
        self.atlas = isinstance(parent, StoryWindow)
        super().__init__(parent, bg="#102532" if self.inline else "#091922")
        self.navigate = navigate
        self.value = ""
        self.place(in_=area if self.inline else parent, x=0, y=0, relwidth=1, relheight=1)
        if self.atlas:
            self.chart = tk.Canvas(self, bg=art.PAPER, highlightthickness=0)
            self.chart.place(relwidth=1, relheight=1)
        self.card = tk.Frame(self, bg="#102532", padx=12, pady=8)
        self.card.columnconfigure((0, 1, 2, 3), weight=1, uniform="key")
        self.card.rowconfigure((3, 4, 5, 6), weight=1, uniform="row")
        if self.inline:
            self.prompt = prompt
            if not self.atlas:
                self.instructions = tk.Label(self, bg="#102532", fg="#f6edda", anchor="w", justify="left")
        else:
            tk.Label(self.card, text=text("Ugrás a részhez", "Jump to section"), anchor="w",
                     bg=art.SEA if self.atlas else "#102532", fg="#ffd078",
                     font=("Georgia" if self.atlas else "Segoe UI", -18, "bold")).grid(
                         row=0, column=0, columnspan=3, sticky="ew", padx=4)
            self.cancel = tk.Button(self.card, text=text("Mégse", "Cancel"), command=self.destroy,
                                    font=("Segoe UI", -15), bg="#19394b", activebackground="#27576e",
                                    fg="white", activeforeground="white", relief="flat", bd=0, cursor="hand2")
            self.cancel.grid(row=0, column=3, sticky="ew", padx=3, pady=3)
            self.cancel.bind("<KeyPress>", self.keypress)
        self.screen = tk.Label(self.card, bg="#091922", fg="#f6edda", font=("Segoe UI", -30, "bold"))
        self.screen.grid(row=1, column=0, columnspan=4, sticky="ew", padx=3, pady=(4, 0))
        self.note = tk.Label(self.card, bg="#102532", font=("Segoe UI", -14))
        self.note.grid(row=2, column=0, columnspan=4, sticky="ew", pady=3)
        self.keys = {}
        for row, values in enumerate(("789⌫", "456H", "123✓", "0.×"), 3):
            for col, key in enumerate(values):
                color, active = ("#205779", "#2c7093") if key.isdigit() else ("#19394b", "#27576e")
                if key == "✓":
                    color, active = "#17664e", "#208364"
                label = text("Törlés", "Clear") if key == "×" else key
                font = ("Segoe UI", -16) if key == "×" else ("Segoe UI Symbol", -23)
                button = tk.Button(self.card, text=label, command=lambda k=key: self.press(k), width=1, height=1,
                                   font=font, bg=color, fg="white", activebackground=active,
                                   activeforeground="white", disabledforeground="#79949c", cursor="hand2",
                                   relief="flat", bd=0)
                button.grid(row=row, column=col, rowspan=2 if key == "✓" else 1, sticky="nsew", padx=3, pady=3)
                self.keys[key] = button
        if self.atlas:
            self.card.configure(bg=art.SEA, highlightbackground=art.GOLD, highlightthickness=2)
            self.screen.configure(bg=art.DEEP, fg=art.GOLD, font=("Georgia", -26, "bold"))
            self.note.configure(bg=art.SEA)
            for key, button in self.keys.items():
                base, hover = (art.TEAL, "#26757a") if key.isdigit() else (art.DEEP, "#27555b")
                if key == "✓":
                    base, hover = "#217455", "#2b9069"
                button.configure(bg=base, fg=art.PAPER, activebackground=hover, activeforeground="#fff3c9",
                                 disabledforeground="#88a9a5", relief="raised", bd=1)
                if key.isdigit():
                    button.configure(font=("Georgia", -23, "bold"))
        self.bind("<Configure>", self.resize)
        for widget in (self, *self.keys.values()):
            widget.bind("<KeyPress>", self.keypress)
        self.update_value()
        self.lift()
        if not self.inline:
            self.grab_set()
            self.focus_set()

    def resize(self, event):
        if self.atlas:
            self.arrange_chart(event.width, event.height)
            return
        if self.inline:
            w, h = event.width, event.height
            compact = h < 320
            size = max(15, min(32, w // 37, h // 21))
            self.instructions.configure(text=self.prompt.splitlines()[-1] if compact else self.prompt,
                                        font=("Segoe UI", -size), wraplength=max(1, w - 40))
            self.instructions.place(x=18, y=4 if compact else 12, width=max(1, w - 36))
            top = self.instructions.winfo_reqheight() + (4 if compact else 20)
            self.card.configure(pady=2 if compact else 8)
            self.card.place(relx=.5, y=top, anchor="n", width=min(580, w), height=max(1, min(480, h - top)))
            return
        self.card.place(relx=.5, rely=.5, anchor="center", width=min(420, event.width - 12),
                        height=min(470, event.height - 12))

    def arrange_chart(self, width, height):
        if min(width, height) < 10:
            return
        self.chart.delete("all")
        self.scene = ImageTk.PhotoImage(art.panorama(width, height), master=self.chart)
        self.chart.create_image(0, 0, anchor="nw", image=self.scene)
        compact = height < 335
        top = 0
        if self.inline:
            size = max(14, min(30, width // 37, height // 19))
            label = self.chart.create_text(width/2, 6 if compact else 18, anchor="n", width=width-28,
                                           text=self.prompt.splitlines()[-1], fill=art.INK,
                                           font=("Georgia", -size), justify="center")
            top = self.chart.bbox(label)[3] + (4 if compact else 10)
        w = min(width-12, max(286 if self.inline else 340, min(538, int(width*.46))))
        h = min(height-top-(5 if compact else 16), max(330, min(535, int(w*1.06))))
        y = top + max(0, (height-top-h)//3)
        self.card.configure(padx=5 if compact else 12, pady=2 if compact else 10)
        self.card.place(relx=.5, y=y, anchor="n", width=w, height=max(1, h))

    def keypress(self, event):
        if event.keysym == "Escape":
            if self.inline:
                return
            self.destroy()
        elif event.keysym in ("Return", "KP_Enter"):
            self.press("✓")
        elif event.keysym in ("BackSpace", "Delete"):
            self.press("⌫" if event.keysym == "BackSpace" else "×")
        elif event.char and event.char in "0123456789.,hH":
            self.press(event.char.upper().replace(",", "."))
        else:
            return
        return "break"

    def update_value(self):
        if self.inline:
            self.note.grid_remove()
            self.screen.configure(text=self.value or text("Helyszín száma", "Location number"),
                                  font=("Segoe UI", -23, "bold"), fg="#f6edda" if self.value else "#b5d6df")
        else:
            self.screen.configure(text=self.value or "—")
            self.note.configure(text=text("Részszám, például 3.1 vagy H1.3", "Section number, e.g. 3.1 or H1.3"),
                                fg="#b5d6df")
        self.keys["✓"].configure(state="normal" if re.fullmatch(NUMBER, self.value) else "disabled")
        self.keys["."].configure(state="normal" if self.value.lstrip("H").isdigit() else "disabled")
        if self.atlas:
            self.screen.configure(font=("Georgia", -22, "bold"), fg=art.GOLD if self.value else "#c1d9cf")
            self.keys["H"].configure(bg="#99622e" if self.value.startswith("H") else art.DEEP)
        else:
            self.keys["H"].configure(bg="#276f87" if self.value.startswith("H") else "#19394b")
        more_digits = re.fullmatch(NUMBER, self.value + "0")
        for digit in "0123456789":
            self.keys[digit].configure(state="normal" if more_digits else "disabled")

    def notice(self, message, *, error=False):
        self.note.grid()
        self.note.configure(text=message, fg="#ffb5a4" if error else art.GOLD,
                            wraplength=max(235, self.card.winfo_width()-40))

    def press(self, key):
        if self.inline:
            self.focus_set()
        if key == "✓":
            if re.fullmatch(NUMBER, self.value):
                if self.navigate(self.value):
                    if not self.inline:
                        self.destroy()
                else:
                    self.notice(text("Nincs ilyen rész a kötetben.", "Section not found in the book."), error=True)
            return
        if key == "⌫":
            self.value = self.value[:-1]
        elif key == "×":
            self.value = ""
        elif key == "H":
            self.value = self.value[1:] if self.value.startswith("H") else "H" + self.value
        elif key == "." and self.value.lstrip("H").isdigit():
            self.value += key
        elif key.isdigit() and re.fullmatch(NUMBER, self.value + key):
            self.value += key
        self.update_value()

    def destroy(self):
        if self.grab_current() is self:
            self.grab_release()
            self.master.focus_set()
        super().destroy()


class StoryWindow(tk.Toplevel):
    BG = art.DEEP
    PAPER = art.PAPER
    GOLD = art.GOLD
    INK = art.INK

    def __init__(self, reader):
        super().__init__(reader, bg=self.BG)
        self.reader = reader
        self.ship_pad = None
        self.log_layer = self.journal = None
        self.full = False
        self.buttons = []
        self.title(text("Szunnyadó istenek – Mesélő", "Sleeping Gods – Narrator"))
        self.minsize(540, 360)
        self.geometry("940x650")
        self.bind("<F11>", lambda _: self.toggle_full())
        self.bind("<Escape>", self.escape)

        header = tk.Frame(self, bg=self.BG)
        header.pack(fill="x", padx=16, pady=10)
        self.rose = ImageTk.PhotoImage(art.compass(44), master=self)
        self.emblem = tk.Label(header, image=self.rose, bg=self.BG, bd=0)
        self.emblem.pack(side="left", padx=(0, 10))
        self.heading = tk.Label(header, fg=self.GOLD, bg=self.BG, anchor="w")

        def control(label, command):
            button = tk.Button(header, text=label, command=command, bg=art.SEA, fg=self.PAPER,
                               activebackground=art.TEAL, activeforeground="white", relief="flat",
                               disabledforeground="#83a6a3", font=("Segoe UI", -15), cursor="hand2",
                               padx=10, pady=5, bd=0)
            button.pack(side="right", padx=(6, 0))
            return button

        self.close_button = control(text("Bezárás", "Close"), self.destroy)
        self.full_button = control(text("Teljes képernyő  F11", "Fullscreen  F11"), self.toggle_full)
        self.back = control(text("‹  Vissza", "‹  Back"), reader.undo)
        self.jump_button = control(text("Ugrás  ↗", "Jump  ↗"), self.jump)
        self.jump_button.configure(bg=art.TEAL, activebackground="#24757a")
        if reader.journal is not None:
            self.log_button = control(text("Hajónapló", "Ship's log"), self.open_journal)
            self.log_button.configure(fg=art.GOLD)
        self.mode_label = tk.StringVar(self, reader.MODES[reader.mode])
        self.mode_picker = tk.OptionMenu(header, self.mode_label, *reader.MODES.values(), command=reader.change_mode)
        self.chevron = tk.PhotoImage(master=self, width=16, height=7)
        for i in range(5):
            self.chevron.put(self.GOLD, to=(5+i, 1+i, 15-i, 2+i))
        self.mode_picker.configure(bg=art.SEA, fg=self.GOLD, activebackground=art.TEAL,
                                   activeforeground="white", highlightthickness=0, bd=0,
                                   indicatoron=False, image=self.chevron, compound="right",
                                   font=("Segoe UI", -15), padx=8, pady=5, cursor="hand2")
        self.mode_picker.pack(side="right", padx=(6, 0))
        self.heading.pack(side="left", fill="x", expand=True)

        content = tk.Frame(self, bg=self.PAPER)
        content.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self.page = tk.Canvas(content, bg=self.PAPER, highlightthickness=0)
        self.page.place(relwidth=1, relheight=1)
        self.body = tk.Text(content, wrap="word", width=1, height=1, bd=0, highlightthickness=0,
                            bg=self.PAPER, fg=self.INK, padx=6, pady=2, spacing2=5, spacing3=6,
                            selectbackground=art.TEAL, selectforeground="white", cursor="arrow")
        self.body.tag_configure("summary", foreground=art.COPPER)
        self.body.tag_configure("choice", foreground=art.TEAL)
        for tag, color in (("trial", "#764513"), ("cost", "#923220"), ("quest", "#584181"),
                           ("reward", "#116048"), ("keyword", art.TEAL)):
            self.body.tag_configure(tag, foreground=color)
        self.body.tag_configure("hint", foreground=art.TEAL, spacing1=4, spacing3=5)
        self.page_scroll = ttk.Scrollbar(content, command=self.body.yview)
        self.body.configure(yscrollcommand=self.page_scroll.set)
        self.page.bind("<Configure>", self.layout_page)
        self.body.bind("<Configure>", self.paint_page)

        # Keep decisions accessible even when the passage itself needs scrolling.
        self.panel = tk.Frame(self, bg=self.BG)
        self.canvas = tk.Canvas(self.panel, bg=self.BG, highlightthickness=0, height=1)
        self.scroll = ttk.Scrollbar(self.panel, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.actions = tk.Frame(self.canvas, bg=self.BG)
        self.item = self.canvas.create_window(0, 0, window=self.actions, anchor="nw")
        self.canvas.bind("<Configure>", self.fit_width)
        self.actions.bind("<Configure>", self.fit_height)
        self.bind("<Configure>", self.resize)
        self.resize()
        self.render()

    def jump(self):
        return self.reader.jump(self)

    def open_journal(self):
        # Stay inside the calibrated window, even on a borderless second monitor.
        if self.log_layer is None:
            self.log_layer = tk.Frame(self, bg=self.BG)
            bar = tk.Frame(self.log_layer, bg=self.BG)
            bar.pack(fill="x", padx=14, pady=(8, 0))
            self.return_button = tk.Button(
                bar, text=text("‹  Vissza a Mesélőhöz", "‹  Back to narrator"), command=self.close_journal,
                font=("Segoe UI", -17, "bold"), bg=art.TEAL, fg=art.PAPER, padx=14, pady=6, bd=0,
                activebackground="#24757a", activeforeground="white", cursor="hand2")
            self.return_button.pack(side="left")
            tk.Label(bar, text=text("Hajónapló", "Ship's log"), font=("Georgia", -23, "bold"),
                     bg=self.BG, fg=self.GOLD).pack(side="right", padx=12)
            main = self.reader.journal
            self.journal = Journal(self.log_layer, main.atlas, session=main.session, on_resume=self.close_journal)
            self.journal.pack(fill="both", expand=True)
        self.log_layer.place(relwidth=1, relheight=1)
        self.log_layer.lift()
        self.return_button.focus_set()

    def close_journal(self):
        self.log_layer.place_forget()
        self.focus_set()

    def escape(self, event):
        if self.log_layer is not None and self.log_layer.winfo_manager():
            self.close_journal()
        elif self.full:
            self.toggle_full()

    def render(self):
        reader = self.reader
        self.mode_label.set(reader.MODES[reader.mode])
        self.heading.configure(text=text("{}. rész", "Section {}").format(reader.key)
                               if reader.key else reader.heading.cget("text"))
        self.back.configure(state="normal" if reader.history else "disabled")
        body = reader.current_body
        if not reader.state:
            body = (text("Szálljatok hajóra, majd adjátok meg a helyszín számát.",
                         "Board the ship and enter a location number.") if reader.helm else
                    text("Válasszatok helyszínt az Útitársban.", "Choose a location in the companion."))
        fill_passage(self.body, body, reader.choice_title, reader.hint)
        reader.sync_ship_pad(self, self.body.master)
        if self.log_layer is not None and self.log_layer.winfo_manager():
            self.log_layer.lift()
        self.layout_page()
        for button in self.buttons:
            button.destroy()
        self.buttons.clear()
        self.panel.pack_forget()
        if not reader.options:
            return
        self.panel.pack(side="bottom", fill="x", padx=11, pady=(0, 10), before=self.body.master)
        self.canvas.yview_moveto(0)
        for label, command, outcome in reader.options:
            color, active = {SUCCESS: ("#1b684e", "#25845f"), FAILURE: ("#913f30", "#ad5139")}.get(
                outcome, (art.TEAL, "#246f74"))
            button = tk.Button(self.actions, text=label, command=command or self.jump, bg=color, fg=self.PAPER,
                               activebackground=active, activeforeground="white", relief="raised",
                               anchor="w", justify="left", cursor="hand2", bd=1, padx=16, pady=10)
            button.bind("<MouseWheel>", self.wheel)
            self.buttons.append(button)
        self.fit_width()

    def layout_page(self, event=None):
        width, height = self.page.winfo_width(), self.page.winfo_height()
        if self.reader.on_ship or min(width, height) < 50:
            return
        margin = max(23, min(60, width // 28))
        top = min(36, max(12, height // 16))
        self.body.place(x=margin, y=top, width=width-2*margin)
        if self.body.winfo_width() == width-2*margin and self.body.winfo_y() == top:
            self.paint_page()

    def paint_page(self, event=None):
        """Use only the space left after the last printed line for the illustration."""
        page = self.page
        w, h = page.winfo_width(), page.winfo_height()
        if self.reader.on_ship or min(w, h) < 50:
            return
        top = self.body.winfo_y()
        text_height = int(self.body.tk.call(self.body, "count", "-update", "-ypixels", "1.0", "end")) + 6
        available = h - 2*top
        scene_height = min(h - top - text_height, round(w*.44), round(h*.65))
        if scene_height < 100:
            scene_height = 0
        area = h - top - scene_height if scene_height else available
        if self.body.winfo_height() != area:
            self.body.place_configure(height=max(1, area))
        if text_height > available:
            self.page_scroll.place(x=w-22, y=top, width=15, height=max(1, available))
        else:
            self.page_scroll.place_forget()
        if getattr(self, "painted_size", None) == (w, h, scene_height):
            return
        self.painted_size = w, h, scene_height
        page.delete("all")
        self.illustration = None
        if scene_height:
            self.illustration = ImageTk.PhotoImage(art.panorama(w, scene_height, fade=True), master=page)
            page.create_image(0, h-scene_height, anchor="nw", image=self.illustration)
        edge = "#b5864b"
        page.create_rectangle(5, 5, w-6, h-6, outline=edge)
        for x, dx in ((9, 1), (w-10, -1)):
            for y, dy in ((9, 1), (h-10, -1)):
                page.create_line(x+26*dx, y, x, y, x, y+26*dy, fill=edge, width=2)
                page.create_polygon(x+4*dx, y+4*dy, x+13*dx, y+4*dy, x+4*dx, y+13*dy, fill=edge)

    def wheel(self, event):
        if self.actions.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def resize(self, event=None):
        if event is not None and event.widget is not self:
            return
        width, height = self.winfo_width(), self.winfo_height()
        compact = width < 760
        if compact and self.heading.pack_info()["side"] != "top":
            self.heading.pack(side="top", fill="x", expand=False, before=self.close_button, pady=(0, 6))
        elif not compact and self.heading.pack_info()["side"] != "left":
            self.heading.pack(side="left", fill="x", expand=True, after=self.mode_picker, pady=0)
        if self.reader.journal is not None:
            for button in (self.log_button, self.jump_button, self.back, self.close_button, self.full_button):
                button.configure(padx=4 if width < 620 else 10)
        if self.full:
            label = text("Ablak  Esc", "Window  Esc") if width >= 800 else "Esc"
        else:
            label = text("Teljes képernyő  F11", "Fullscreen  F11") if width >= 800 else "F11"
        self.full_button.configure(text=label)
        size = max(18, min(40, width // 36, height // 22))
        self.heading.configure(font=("Georgia", -size, "bold"))
        self.body.configure(font=("Georgia", -size))
        self.body.tag_configure("choice", font=("Georgia", -size, "bold"))
        self.body.tag_configure("summary", font=("Georgia", -size, "italic"))
        self.body.tag_configure("hint", font=("Segoe UI", -max(16, round(size*.78)), "bold"))
        self.button_font = ("Georgia", -max(16, round(size * .80)), "bold")
        self.fit_width()
        self.fit_height()

    def fit_width(self, event=None):
        width = max(1, self.canvas.winfo_width())
        self.canvas.itemconfigure(self.item, width=width)
        columns = 2 if width >= 720 and len(self.buttons) >= 2 else 1
        self.actions.columnconfigure(0, weight=1, uniform="choices")
        self.actions.columnconfigure(1, weight=columns - 1, uniform="choices" if columns == 2 else "")
        for index, button in enumerate(self.buttons):
            button.configure(font=self.button_font, wraplength=max(160, width // columns - 48))
            last_odd = columns == 2 and index == len(self.buttons) - 1 and index % 2 == 0
            button.grid(row=index // columns, column=index % columns, columnspan=2 if last_odd else 1,
                        sticky="nsew", padx=3, pady=3)

    def fit_height(self, event=None):
        needed = self.actions.winfo_reqheight()
        height = min(needed, max(90, round(self.winfo_height() * .42)))
        self.canvas.configure(height=height, scrollregion=(0, 0, self.canvas.winfo_width(), needed))
        if needed > height:
            self.scroll.pack(side="right", fill="y")
        else:
            self.scroll.pack_forget()

    def place_full(self):
        table = self.reader.table_settings.current()
        monitors = displays.monitors()
        target = next((m for m in monitors if m.device == table.get("device")), None)
        if not target:
            cx = self.winfo_rootx() + self.winfo_width() // 2
            cy = self.winfo_rooty() + self.winfo_height() // 2
            target = next((m for m in monitors for x, y, w, h in [m.bounds]
                           if x <= cx < x+w and y <= cy < y+h), next(iter(monitors), None))
        displays.place(self, target, table, True, (940, 650))
        self.lift()

    def toggle_full(self):
        self.full = not self.full
        if self.full:
            self.previous_state = self.state()
            self.previous_geometry = self.geometry()
            self.minsize(1, 1)
            self.place_full()
        else:
            self.attributes("-fullscreen", False)
            self.attributes("-topmost", False)
            self.overrideredirect(False)
            self.minsize(540, 360)
            self.geometry(self.previous_geometry)
            self.state(self.previous_state)
        self.resize()
        self.focus_set()

    def destroy(self):
        self.reader.stage = None
        super().destroy()
