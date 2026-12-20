"""Review and reorder a batch of scans without changing the source files."""

import queue
import threading
from tkinter import BooleanVar

import customtkinter as ctk
from PIL import Image

from library import text
from scan_tools import trim_scanner
from stitch import suggest_pairs


class ScanOrder(ctk.CTkToplevel):
    def __init__(self, parent, pages, split):
        super().__init__(parent)
        self.title(text("Felvételek rendezése", "Arrange scans"))
        self.geometry("870x690")
        self.minsize(780, 490)
        self.transient(parent)
        self.bind("<Escape>", lambda _: self.destroy())
        self.pages = pages
        self.split = split
        self.order = list(range(len(pages)))
        self.samples = []
        self.photos = []
        self.buttons = []
        self.unmatched = set()
        self.selected = self.result = None
        self.whole = BooleanVar(self, False)
        self.events = queue.Queue()

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=(16, 8))
        self.auto = ctk.CTkButton(bar, text=text("Automatikus párosítás", "Auto-pair scans"),
                                  command=self.match, state="disabled")
        if split:
            self.auto.pack(side="left")
            if len(pages) % 2 == 0:
                ctk.CTkCheckBox(bar, text=text("Teljes lapok cseréje", "Swap whole pages"),
                                variable=self.whole, command=self.reset_selection).pack(side="left", padx=18)
        self.instruction = ctk.CTkLabel(bar, text=text("Kattints két képre a cseréhez.",
                                                       "Click two images to swap them."))
        self.instruction.pack(side="right")
        self.note = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=720)
        self.note.pack(fill="x", padx=16, pady=(0, 8))
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=16, pady=14)
        self.apply = ctk.CTkButton(footer, text=text("Sorrend alkalmazása", "Apply order"),
                                   command=self.accept, state="disabled")
        self.apply.pack(side="right")
        ctk.CTkButton(footer, text=text("Mégse", "Cancel"), width=90, fg_color="transparent", border_width=1,
                      command=self.destroy).pack(side="right", padx=10)
        ctk.CTkLabel(footer, text=text("Az oldalszámok a helyükön maradnak.",
                                        "Page numbers stay in their positions.")).pack(side="left")
        self.grid_area = ctk.CTkScrollableFrame(self)
        self.grid_area.pack(fill="both", expand=True, padx=12)
        for column in range(2 if split else 4):
            self.grid_area.columnconfigure(column, weight=1, uniform="scans")
        self.after(10, self.load_next)

    def load_next(self):
        i = len(self.samples)
        if i == len(self.pages):
            self.set_ready(True)
            self.note.configure(text=text("Ellenőrizd a nyomtatott oldalszámokat az alkalmazás előtt.",
                                          "Check printed page numbers before applying."))
            return
        self.note.configure(text=text("Előnézetek: {} / {}", "Previews: {} / {}").format(i+1, len(self.pages)))
        try:
            image = trim_scanner(self.pages[i].read(400))
        except Exception as exc:
            self.note.configure(text=str(exc))
            return
        self.samples.append(image)
        thumb = image.copy()
        thumb.thumbnail((144, 142), Image.Resampling.LANCZOS)
        self.photos.append(ctk.CTkImage(light_image=thumb, size=thumb.size))
        size = 2 if self.split else 1
        if i % size == 0:
            self.card = ctk.CTkFrame(self.grid_area)
            self.card.grid(row=i//4, column=(i % 4)//size, sticky="nsew", padx=5, pady=5)
            if self.split:
                ctk.CTkLabel(self.card, text=text("{}. lap", "Sheet {}").format(i//2+1),
                             font=ctk.CTkFont(weight="bold")).pack()
        button = ctk.CTkButton(self.card, width=156, height=176, text="", compound="top", state="disabled",
                               border_width=2, fg_color="#102532", hover_color="#21475b",
                               command=lambda index=i: self.pick(index))
        button.pack(side="left", fill="both", expand=True, padx=4, pady=(0, 6))
        self.buttons.append(button)
        self.draw(i)
        self.after(1, self.load_next)

    def set_ready(self, ready):
        state = "normal" if ready else "disabled"
        for button in [self.auto, self.apply, *self.buttons]:
            button.configure(state=state)

    def draw(self, i):
        source = self.order[i]
        page = self.pages[source]
        name = page.path.name
        if len(name) > 16:
            name = name[:7] + "…" + name[-8:]
        if page.number is not None:
            name += f" · {page.number+1}"
        size = 2 if self.whole.get() else 1
        active = self.selected is not None and i // size == self.selected // size
        border = "#ffd078" if active else "#de9256" if source in self.unmatched else "#102532"
        self.buttons[i].configure(text=name, image=self.photos[source], border_color=border)

    def reset_selection(self):
        self.selected = None
        for i in range(len(self.buttons)):
            self.draw(i)

    def pick(self, index):
        size = 2 if self.whole.get() else 1
        index -= index % size
        if self.selected is None:
            self.selected = index
            for i in range(index, index + size):
                self.draw(i)
            return
        other = self.selected
        self.order[index:index+size], self.order[other:other+size] = (
            self.order[other:other+size], self.order[index:index+size])
        self.reset_selection()

    def match(self):
        self.set_ready(False)
        self.note.configure(text=text("Közös képrészletek keresése…", "Finding matching details…"))
        samples = [self.samples[i] for i in self.order]

        def worker():
            try:
                self.events.put(suggest_pairs(samples))
            except Exception as exc:
                self.events.put(exc)

        threading.Thread(target=worker, daemon=True).start()
        self.after(80, self.poll)

    def poll(self):
        try:
            result = self.events.get_nowait()
        except queue.Empty:
            self.after(80, self.poll)
            return
        self.set_ready(True)
        if isinstance(result, Exception):
            self.note.configure(text=str(result))
            return
        pairs, unmatched = result
        self.unmatched = {self.order[i] for i in unmatched}
        self.order = [self.order[i] for pair in pairs for i in pair] + [self.order[i] for i in unmatched]
        self.reset_selection()
        note = text("{} felvételpár. Ellenőrizd a lapok sorrendjét a nyomtatott számok alapján.",
                    "{} matching pairs. Check sheet order against the printed numbers.").format(len(pairs))
        if unmatched:
            note += text(" Narancssárga: {} bizonytalan felvétel a lista végén.",
                         " Orange: {} uncertain scans at the end.").format(len(unmatched))
        self.note.configure(text=note)

    def accept(self):
        self.result = [self.pages[i] for i in self.order]
        self.destroy()
