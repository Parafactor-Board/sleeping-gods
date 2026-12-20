"""Zoomable scan and explicit review of an OCR correction before editing the draft."""

import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageTk

from library import text


class ScanPreview(ctk.CTkFrame):
    def __init__(self, parent, read, change_source):
        super().__init__(parent, fg_color="transparent")
        self.image = self.box = self.start = None
        self.zoom = 1.0
        self.busy = False
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 6))
        self.minus = ctk.CTkButton(bar, width=34, text="−", command=lambda: self.magnify(.8))
        self.minus.pack(side="left")
        self.reset = ctk.CTkButton(bar, width=64, text="100%", command=lambda: self.magnify(0))
        self.reset.pack(side="left", padx=4)
        self.plus = ctk.CTkButton(bar, width=34, text="+", command=lambda: self.magnify(1.25))
        self.plus.pack(side="left")
        self.read = ctk.CTkButton(bar, width=154, text=text("Kijelölés olvasása", "Read selection"), command=read)
        self.read.pack(side="right")
        self.canvas = tk.Canvas(self, width=1, height=1, bg="#102532", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.paint())
        self.canvas.bind("<MouseWheel>", self.wheel)
        self.canvas.bind("<Button-1>", self.begin)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.finish)
        self.canvas.bind("<Button-3>", lambda e: self.canvas.scan_mark(e.x, e.y))
        self.canvas.bind("<B3-Motion>", lambda e: self.canvas.scan_dragto(e.x, e.y, gain=1))
        self.canvas.bind("<Escape>", lambda _: self.clear())
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", pady=(5, 0))
        self.source_button = ctk.CTkButton(footer, command=change_source, width=112, fg_color="transparent",
                                          border_width=1)
        self.source_button.pack(side="right")
        self.hint = ctk.CTkLabel(footer, anchor="w")
        self.hint.pack(side="left", fill="x", expand=True)

    def source_state(self, ready, pending):
        self.source_button.configure(state="normal" if ready else "disabled",
                                     text=text("Csere elvetése", "Undo change") if pending else
                                     text("Forráscsere…", "Change scan…"))
        self.hint.configure(text=text("Új forrás · nincs mentve", "Unsaved scan change") if pending else
                            text("Bal húzás: kijelölés  ·  Jobb: mozgatás", "Drag to select  ·  Right-drag to pan"))

    def load(self, image, side):
        self.image = image
        self.side = side
        self.zoom = 1.0
        self.clear()
        self.paint()
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)

    def controls(self):
        ready = self.image is not None and not self.busy
        self.canvas.configure(cursor="crosshair" if ready else "arrow")
        self.minus.configure(state="normal" if ready and self.zoom > 1 else "disabled")
        self.plus.configure(state="normal" if ready and self.zoom < 5 else "disabled")
        self.reset.configure(text=f"{self.zoom:.0%}", state="normal" if ready else "disabled")
        self.read.configure(state="normal" if ready and self.box else "disabled")

    def paint(self):
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if self.image is None or min(w, h) < 5:
            return
        iw, ih = self.image.size
        self.left = round(.4 * iw) if self.side == text("Jobb", "Right") else 0
        self.span = iw if self.side == text("Egész", "Full") else round(.6 * iw)
        scale = w / self.span
        if self.span == iw:
            scale = min(scale, h / ih)
        scale = min(scale * self.zoom, 2)
        self.width, self.height = max(1, round(self.span * scale)), max(1, round(ih * scale))
        self.x = max(0, (w - self.width) // 2)
        img = self.image.crop((self.left, 0, self.left + self.span, ih))
        img = img.resize((self.width, self.height), Image.Resampling.BILINEAR)
        self.photo = ImageTk.PhotoImage(img, master=c)
        c.create_image(self.x, 0, anchor="nw", image=self.photo)
        c.configure(scrollregion=(0, 0, max(w, self.width), max(h, self.height)))
        self.start = None
        if self.box:
            x1, y1, x2, y2 = self.box
            factor = self.width / self.span
            c.create_rectangle(self.x + (x1*iw - self.left)*factor, y1*self.height,
                               self.x + (x2*iw - self.left)*factor, y2*self.height,
                               outline="#008aca", width=3, tags="box")

    def wheel(self, event):
        if event.state & 4:
            self.magnify(1.25 if event.delta > 0 else .8, event.x, event.y)
        else:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def magnify(self, factor, x=None, y=None):
        if self.image is None or self.busy or not self.canvas.winfo_ismapped():
            return
        c = self.canvas
        if x is None:
            x, y = c.winfo_width()/2, c.winfo_height()/2
        fx = (c.canvasx(x) - self.x) / self.width
        fy = c.canvasy(y) / self.height
        self.zoom = min(5, max(1, self.zoom * factor))
        self.paint()
        c.xview_moveto((self.x + fx*self.width - x) / max(self.width, c.winfo_width()))
        c.yview_moveto((fy*self.height - y) / max(self.height, c.winfo_height()))
        self.controls()

    def clear(self):
        self.start = self.box = None
        self.canvas.delete("box")
        self.controls()

    def point(self, event):
        x = min(self.x + self.width, max(self.x, self.canvas.canvasx(event.x)))
        y = min(self.height, max(0, self.canvas.canvasy(event.y)))
        return x, y

    def begin(self, event):
        if self.image is not None and not self.busy:
            self.canvas.focus_set()
            self.clear()
            self.start = self.point(event)

    def drag(self, event):
        if self.start:
            self.canvas.delete("box")
            self.canvas.create_rectangle(*self.start, *self.point(event), outline="#008aca", width=3, tags="box")

    def finish(self, event):
        if not self.start:
            return
        self.drag(event)
        x1, y1 = self.start
        x2, y2 = self.point(event)
        self.start = None
        if abs(x2-x1) < 6 or abs(y2-y1) < 4:
            self.clear()
            return
        # Store full-page fractions, independent of the pane, zoom, scroll and OCR resolution.
        left, right = sorted((self.left + (x-self.x)*self.span/self.width) / self.image.width for x in (x1, x2))
        self.box = (left, min(y1, y2)/self.height, right, max(y1, y2)/self.height)
        self.controls()


class SourceReview(ctk.CTkToplevel):
    """Confirm the exact PDF sheet or image before attaching it to a draft."""

    def __init__(self, parent, page, sources):
        super().__init__(parent)
        self.result = None
        self.sources = sources
        self.title(text("Forráscsere", "Change scan"))
        self.transient(parent)
        self.resizable(False, False)
        self.bind("<Escape>", lambda _: self.destroy())
        title = text("{}. oldal · a szerkesztett szöveg megmarad", "Page {} · edited text will be kept").format(page)
        ctk.CTkLabel(self, text=title, font=("Segoe UI", 17, "bold")).pack(anchor="w", padx=18, pady=(12, 0))
        ctk.CTkLabel(self, text=sources[0].path.name, wraplength=460).pack(anchor="w", padx=18, pady=(0, 6))
        frame = ctk.CTkFrame(self, width=480, height=320, fg_color="#102532", corner_radius=0)
        frame.pack(padx=18)
        frame.pack_propagate(False)
        self.picture = tk.Label(frame, bg="#102532", fg="white", wraplength=440)
        self.picture.pack(fill="both", expand=True)
        self.number = tk.StringVar(self, "1")
        if len(sources) > 1:
            nav = ctk.CTkFrame(self, fg_color="transparent")
            nav.pack(pady=(8, 0))
            self.back = ctk.CTkButton(nav, text="‹", width=38, command=lambda: self.step(-1))
            self.back.pack(side="left")
            ctk.CTkLabel(nav, text=text("PDF-oldal", "PDF page")).pack(side="left", padx=10)
            ctk.CTkEntry(nav, textvariable=self.number, width=62, justify="center").pack(side="left")
            ctk.CTkLabel(nav, text=f"/ {len(sources)}").pack(side="left", padx=10)
            self.forward = ctk.CTkButton(nav, text="›", width=38, command=lambda: self.step(1))
            self.forward.pack(side="left")
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", padx=18, pady=14)
        self.apply_button = ctk.CTkButton(footer, text=text("Kép használata", "Use scan"), command=self.accept)
        self.apply_button.pack(side="right")
        ctk.CTkButton(footer, text=text("Mégse", "Cancel"), width=86, fg_color="transparent", border_width=1,
                      command=self.destroy).pack(side="right", padx=10)
        self.number.trace_add("write", self.show)
        self.show()
        self.grab_set()

    def step(self, delta):
        self.number.set(str(self.current + delta))

    def show(self, *_):
        value = self.number.get().strip()
        self.current = int(value) if value.isdecimal() and len(value) <= 6 else 0
        valid = 1 <= self.current <= len(self.sources)
        if len(self.sources) > 1:
            self.back.configure(state="normal" if valid and self.current > 1 else "disabled")
            self.forward.configure(state="normal" if valid and self.current < len(self.sources) else "disabled")
        self.selected = None
        if valid:
            source = self.sources[self.current - 1]
            try:
                image = source.read(640)
                image.thumbnail((476, 316), Image.Resampling.LANCZOS)
            except Exception as exc:
                self.picture.configure(image="", text=str(exc))
            else:
                photo = ImageTk.PhotoImage(image, master=self.picture)
                self.picture.configure(image=photo, text="")
                self.photo = photo
                self.selected = source
        else:
            self.picture.configure(image="", text=text("Adj meg érvényes oldalszámot.", "Enter a valid page number."))
        self.apply_button.configure(state="normal" if self.selected else "disabled")

    def accept(self):
        if self.selected:
            self.result = self.selected
            self.destroy()


class RegionReview(ctk.CTkToplevel):
    def __init__(self, parent, crop, previous, recognized):
        super().__init__(parent)
        self.result = None
        self.title(text("Kijelölt szöveg ellenőrzése", "Review selected text"))
        self.transient(parent)
        self.resizable(False, False)
        self.bind("<Escape>", lambda _: self.destroy())
        image = crop.convert("RGB")
        image.thumbnail((660, 175), Image.Resampling.LANCZOS)
        self.scan = ctk.CTkImage(image, size=image.size)
        ctk.CTkLabel(self, text="", image=self.scan).pack(padx=18, pady=(18, 8))
        if previous:
            ctk.CTkLabel(self, text=text("Ezt a kijelölt szöveget cseréled:", "Text to replace:")).pack(
                anchor="w", padx=18)
            old = ctk.CTkTextbox(self, width=660, height=72, wrap="word", font=("Segoe UI", 15))
            old.pack(padx=18)
            old.insert("1.0", previous)
            old.configure(state="disabled")
        label = (text("Javított szöveg", "Corrected text") if previous else
                 text("Új szöveg a kurzor helyére", "Insert at cursor"))
        ctk.CTkLabel(self, text=label).pack(anchor="w", padx=18, pady=(6, 0))
        self.entry = ctk.CTkTextbox(self, width=660, height=128, wrap="word", font=("Segoe UI", 16), undo=True)
        self.entry.pack(padx=18)
        self.entry.insert("1.0", recognized)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", padx=18, pady=16)
        note = (text("A kötetet csak a Mentés módosítja.", "Save to update the book.") if recognized.strip() else
                text("Nincs találat. Írd be a szöveget a kép alapján.", "No text found. Type it from the scan."))
        self.note = ctk.CTkLabel(footer, text=note)
        self.note.pack(side="left")
        ctk.CTkButton(footer, text=text("Csere", "Replace") if previous else text("Beillesztés", "Insert"),
                      command=self.accept, width=112).pack(side="right")
        ctk.CTkButton(footer, text=text("Mégse", "Cancel"), fg_color="transparent", border_width=1,
                      width=90, command=self.destroy).pack(side="right", padx=10)
        self.grab_set()

    def accept(self):
        value = self.entry.get("1.0", "end-1c")
        if not value.strip():
            self.note.configure(text=text("Adj meg szöveget.", "Enter some text."))
            return
        self.result = value
        self.destroy()
