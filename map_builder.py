"""Scan import dialog for the map manager. Offline by default."""

import os
import queue
import threading
from functools import partial
from pathlib import Path
from tkinter import BooleanVar, StringVar, filedialog, messagebox

import customtkinter as ctk
from PIL import ImageTk

import key_store
from image_ai import local_ai, openai_edit, repair_spine
from library import local_pages, text
from scan_order import ScanOrder
from scan_tools import (PageNumberError, assemble, build_map, enhance, group_scans, page_batches,
                        page_numbers, plan, read_pages)

OFFLINE = text("Helyi képjavítás", "Local enhancement")
LOCAL = text("Helyi AI – Stable Diffusion", "Local AI – Stable Diffusion")
CLOUD = text("Felhős AI – OpenAI", "Cloud AI – OpenAI")


def next_page(folder):
    numbers = [int(n) for p in local_pages(folder) for n in Path(p).stem.split("-") if n.isdecimal()]
    return max(numbers, default=1) + 1


def show_modal(parent, dialog):
    """Restore the outer dialog's grab after closing a nested window."""
    previous = parent.grab_current()
    dialog.wait_visibility()
    dialog.grab_set()
    parent.wait_window(dialog)
    if previous is not None and previous.winfo_exists():
        previous.grab_set()


class Builder(ctk.CTkToplevel):
    def __init__(self, parent, folder, start_page=None):
        super().__init__(parent)
        self.transient(parent)
        self.folder = folder
        self.title(text("Szunnyadó istenek – Térképek készítése", "Sleeping Gods – Create maps"))
        self.geometry("920x630")
        self.minsize(800, 600)
        self.pages = []
        self.numbers = []
        self.numbers_by_mode = {}
        self.position = 0
        self.busy = False
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _: self.close())
        left = ctk.CTkFrame(self, width=305)
        left.pack(side="left", fill="y", padx=(14, 7), pady=14)
        left.pack_propagate(False)
        right = ctk.CTkFrame(self)
        right.pack(side="right", fill="both", expand=True, padx=(7, 14), pady=14)

        self.browse = ctk.CTkButton(left, text=text("Szkennelések tallózása…", "Browse scans…"),
                                    height=36, command=self.choose)
        self.browse.pack(fill="x", padx=16, pady=(18, 6))
        self.count = ctk.CTkLabel(left, text="PDF, JPG, PNG, WebP", anchor="w", justify="left")
        self.count.pack(fill="x", padx=16)
        self.split = BooleanVar(self, False)
        self.two_pass = ctk.CTkCheckBox(left, text=text("2 átfedő felvétel laponként",
                                                       "2 overlapping scans per page"),
                                        variable=self.split, command=self.group_changed)
        self.two_pass.pack(anchor="w", padx=16, pady=(12, 6))
        self.pairs = BooleanVar(self, True)
        self.trim = BooleanVar(self, True)
        self.join = ctk.CTkCheckBox(left, text=text("Oldalak összefűzése páronként", "Join pages in pairs"),
                                    variable=self.pairs, command=self.first)
        self.join.pack(anchor="w", padx=16, pady=6)
        self.crop = ctk.CTkCheckBox(left, text=text("Szegély és gerinc javítása", "Trim margins and repair spine"),
                                    variable=self.trim, command=self.preview)
        self.crop.pack(anchor="w", padx=16, pady=6)
        numbering = ctk.CTkFrame(left, fg_color="transparent")
        numbering.pack(fill="x", padx=16, pady=8)
        ctk.CTkLabel(numbering, text=text("Számozás innen", "Number from")).pack(side="left")
        self.start = ctk.CTkEntry(numbering, width=62)
        self.start.insert(0, str(start_page if start_page is not None else next_page(folder)))
        self.start.pack(side="left", padx=10)
        self.fill_button = ctk.CTkButton(numbering, text=text("Kitöltés", "Fill all"), width=86,
                                         command=self.fill_numbers, state="disabled")
        self.fill_button.pack(side="right")
        ctk.CTkLabel(left, text=text("Feldolgozás módja", "Processing mode"), anchor="w").pack(
            fill="x", padx=16, pady=(4, 0))
        self.method = ctk.CTkOptionMenu(left, values=[OFFLINE, LOCAL, CLOUD], command=self.select_method)
        self.method.pack(fill="x", padx=16, pady=(0, 6))
        self.key_label = ctk.CTkLabel(left, text="", anchor="w")
        self.key_label.pack(fill="x", padx=16)
        self.key = ctk.CTkEntry(left, show="•", exportselection=False)
        self.key.pack(fill="x", padx=16, pady=(0, 4))
        self.key_actions = ctk.CTkFrame(left, fg_color="transparent")
        self.save_key_button = ctk.CTkButton(self.key_actions, width=135, text=text("Kulcs mentése", "Save key"),
                                            command=self.save_key)
        self.save_key_button.pack(side="left")
        self.forget_button = ctk.CTkButton(self.key_actions, width=128, text=text("Kulcs törlése", "Forget key"),
                                          fg_color="transparent", border_width=1, command=self.forget_key)
        self.forget_button.pack(side="right")
        self.info = ctk.CTkLabel(left, text="", wraplength=268, justify="left", anchor="w")
        self.info.pack(fill="x", padx=16, pady=6)
        self.return_button = ctk.CTkButton(left, text=text("Vissza a térképekhez", "Back to maps"),
                                           command=self.close, fg_color="transparent", border_width=1)
        self.return_button.pack(side="bottom", fill="x", padx=16, pady=(0, 16))
        self.run_button = ctk.CTkButton(left, text=text("Térképek készítése", "Create maps"),
                                        height=36, state="disabled", command=self.run)
        self.run_button.pack(side="bottom", fill="x", padx=16, pady=(8, 6))
        self.method_changed(OFFLINE)

        header = ctk.CTkFrame(right, fg_color="transparent")
        header.pack(fill="x", padx=14, pady=10)
        self.arrange = ctk.CTkButton(header, text=text("Sorrend…", "Arrange…"), width=92,
                                     command=self.arrange_scans, state="disabled")
        self.arrange.pack(side="right", padx=(8, 0))
        self.caption = ctk.CTkLabel(header, text=text("Előnézet", "Preview"), anchor="w",
                                    justify="left", wraplength=310, font=ctk.CTkFont(weight="bold"))
        self.caption.pack(side="left", fill="x", expand=True)
        self.status = ctk.CTkLabel(right, text=text("Csak olyan szkennelést használj, amelyet jogosult vagy feldolgozni.",
                                                    "Only process scans you have permission to use."),
                                   wraplength=420, justify="left")
        self.status.pack(side="bottom", pady=10, padx=12)
        self.progress = ctk.CTkProgressBar(right)
        self.progress.set(0)
        self.progress.pack(side="bottom", fill="x", padx=14, pady=(6, 0))
        nav = ctk.CTkFrame(right, fg_color="transparent")
        nav.pack(side="bottom", pady=8)
        self.back = ctk.CTkButton(nav, width=42, text="‹", command=lambda: self.step(-1), state="disabled")
        self.back.pack(side="left")
        self.counter = ctk.CTkLabel(nav, text="–", width=100)
        self.counter.pack(side="left")
        self.forward = ctk.CTkButton(nav, width=42, text="›", command=lambda: self.step(1), state="disabled")
        self.forward.pack(side="left")
        fields = ctk.CTkFrame(right, fg_color="transparent", height=1)
        fields.pack(side="bottom", pady=(6, 0))
        self.number_fields = []
        for _ in range(2):
            label = ctk.CTkLabel(fields, text="")
            entry = ctk.CTkEntry(fields, width=76, justify="center")
            self.number_fields.append((label, entry))
        self.canvas = ctk.CTkCanvas(right, bg="#091922", width=1, height=1, highlightthickness=0)
        self.canvas.pack(expand=True, fill="both", padx=14)
        self.sample = None
        self.canvas.bind("<Configure>", lambda e: self.paint())

    def select_method(self, mode):
        self.method_changed(mode)
        self.preview()

    def method_changed(self, mode):
        self.key.configure(state="normal")
        if mode == CLOUD:
            self.key_actions.pack(fill="x", padx=16, pady=4, before=self.info)
            self.refresh_key()
            self.key.focus_set()
            return
        self.key_actions.pack_forget()
        self.key.delete(0, "end")
        self.key.configure(state="disabled")
        self.key_label.configure(text=text("OpenAI API-kulcs · csak felhős AI-hoz", "OpenAI API key · cloud AI only"))
        if mode == LOCAL:
            note = text("Helyi Stable Diffusion WebUI és modell szükséges (127.0.0.1:7860, --api). "
                        "Ellenőrizd a számokat az eredetin.", "Requires local Stable Diffusion WebUI and model "
                        "(127.0.0.1:7860, --api). Check numbers against the scan.")
        else:
            note = text("Offline, AI nélkül. Javítja a színeket és az élességet. A számok és a feliratok megmaradnak.",
                        "Offline, without AI. Improves colours and clarity while retaining numbers and labels.")
        self.info.configure(text=note)

    def refresh_key(self):
        label = text("OpenAI API-kulcs", "OpenAI API key")
        try:
            saved = bool(key_store.load())
        except OSError:
            saved = False
            self.save_key_button.configure(state="disabled")
            note = text("A Windows kulcstára nem elérhető. A kulcsot kézzel is megadhatod.",
                        "Windows Credential Manager unavailable. Enter a key manually.")
        else:
            self.save_key_button.configure(state="normal")
            if saved:
                label += text(" · mentve a Windowsban", " · saved in Windows")
                note = text("Üres mezőnél a mentett kulcsot használjuk.", "Leave blank to use the saved key.")
            elif os.environ.get("OPENAI_API_KEY", "").strip():
                note = text("Üres mezőnél az OPENAI_API_KEY érvényes.", "Leave blank to use OPENAI_API_KEY.")
            else:
                note = text("A mentés opcionális, a Windows kulcstárába történik.",
                            "Optionally save your key in Windows Credential Manager.")
        self.key_label.configure(text=label)
        self.forget_button.configure(state="normal" if saved else "disabled")
        self.info.configure(text=note + text(" A képküldés jóváhagyást kér és díjköteles lehet.",
                                             " Uploads require confirmation and may incur charges."))

    def save_key(self):
        try:
            key_store.save(self.key.get().strip())
        except ValueError:
            messagebox.showerror(self.title(), text("Illeszd be az API-kulcsot szóközök nélkül.",
                                                    "Paste the API key without spaces."), parent=self)
            self.key.focus_set()
            return
        except OSError:
            messagebox.showerror(self.title(), text("A Windows nem tudta menteni a kulcsot.",
                                                    "Windows could not save the key."), parent=self)
            return
        self.key.delete(0, "end")
        self.refresh_key()

    def forget_key(self):
        if not messagebox.askyesno(self.title(), text("Törlöd a mentett OpenAI-kulcsot a Windows kulcstárából?",
                                                      "Remove the saved OpenAI key from Windows Credential Manager?"),
                                   default="no", parent=self):
            return
        try:
            key_store.forget()
        except OSError:
            messagebox.showerror(self.title(), text("A Windows nem tudta törölni a kulcsot.",
                                                    "Windows could not remove the key."), parent=self)
            return
        self.refresh_key()

    def arrange_scans(self):
        dialog = ScanOrder(self, self.pages, self.split.get())
        show_modal(self, dialog)
        if dialog.result is not None:
            self.pages = dialog.result
            self.progress.set(0)
            self.first()

    def choose(self):
        paths = filedialog.askopenfilenames(parent=self, title=text("Szkennelések", "Scans"),
                                            filetypes=[(text("Térképek", "Maps"), "*.pdf *.jpg *.jpeg *.png *.webp")])
        if not paths:
            return
        try:
            self.pages = read_pages(paths)
        except Exception as exc:
            messagebox.showerror(self.title(), str(exc), parent=self)
            return
        self.progress.set(0)
        self.numbers_by_mode.clear()
        self.group_changed()

    def group_changed(self):
        split = self.split.get()
        step = 2 if split else 1
        count = len(self.pages) // step
        if split not in self.numbers_by_mode:
            self.numbers_by_mode[split] = [StringVar(self) for _ in range(count)]
        self.numbers = self.numbers_by_mode[split]
        if self.pages:
            self.pairs.set(count >= 2)
            self.count.configure(text=text("{} felvétel · {} teljes oldal\nOldalszám nélkül a lap kimarad.",
                                           "{} scans · {} full pages\nLeave a page number blank to skip it.").format(
                                               len(self.pages), count))
        self.first()

    def fill_numbers(self):
        try:
            start = page_numbers([self.start.get()])[0]
            values = page_numbers(range(start, start + len(self.numbers)))
        except PageNumberError:
            messagebox.showerror(self.title(), text("A teljes számsor 1 és 9999 közé essen.",
                                                    "All page numbers must be between 1 and 9999."), parent=self)
            self.start.focus_set()
            return
        for variable, number in zip(self.numbers, values):
            variable.set(str(number))
        self.first()

    def preview_batches(self):
        # Until a number is entered, estimate it from the preceding sheet or the starting number.
        start = self.start.get().strip()
        number = int(start) if start.isdecimal() and len(start) <= 4 else 2
        numbers = []
        for var in self.numbers:
            raw = var.get().strip()
            if raw.isdecimal() and len(raw) <= 4:
                number = int(raw)
            numbers.append(number)
            number += 1
        return page_batches(numbers, self.pairs.get())

    def first(self):
        self.position = 0
        self.preview()

    def step(self, delta):
        self.position += delta
        self.preview()

    def preview(self):
        self.arrange.configure(state="normal" if len(self.pages) > 1 else "disabled")
        try:
            pages = group_scans(self.pages, self.split.get())
        except ValueError as exc:
            pages = []
            self.status.configure(text=str(exc))
        batches = self.preview_batches() if pages else []
        total = len(batches)
        self.position = max(0, min(self.position, total - 1))
        indices = batches[self.position] if batches else range(0)
        batch = [pages[i] for i in indices]
        self.back.configure(state="normal" if self.position else "disabled")
        self.forward.configure(state="normal" if self.position + 1 < total else "disabled")
        self.counter.configure(text=f"{self.position + 1} / {total}" if total else "–")
        self.fill_button.configure(state="normal" if pages else "disabled")
        labels = (text("Bal oldal", "Left page"), text("Jobb oldal", "Right page")) if len(batch) == 2 else (
            text("Oldalszám", "Page number"),)
        for j, (label, entry) in enumerate(self.number_fields):
            if j < len(batch):
                label.configure(text=labels[j])
                entry.configure(textvariable=self.numbers[indices[j]], state="normal")
                label.pack(side="left", padx=(12, 6))
                entry.pack(side="left", padx=(0, 12))
            else:
                label.pack_forget()
                entry.pack_forget()
        self.run_button.configure(state="disabled")
        self.sample = None
        self.caption.configure(text=text("Előnézet", "Preview"))
        if not self.pages:
            if self.split.get():
                note = text("Laponként két felvétel kell legalább 25% átfedéssel. A sorrendet felismerjük.",
                            "Use two scans per page with at least 25% overlap. Order is detected automatically.")
            else:
                note = text("Csak olyan szkennelést használj, amelyet jogosult vagy feldolgozni.",
                            "Only process scans you have permission to use.")
            self.status.configure(text=note)
        if batch:
            def label(p):
                return f"{p.path.name} · {p.number + 1}" if p.number is not None else p.path.name

            self.caption.configure(text="\n".join(" + ".join(map(label, p)) if isinstance(p, tuple) else label(p)
                                                  for p in batch))
            try:
                self.sample = assemble(batch, self.trim.get(), 800)
            except Exception as exc:
                self.status.configure(text=str(exc) + text(" A „Sorrend…” gombbal átrendezheted a felvételeket.",
                                                          " Use Arrange to reorder scans."))
            else:
                if self.pairs.get() and len(pages) < 2:
                    self.status.configure(text=text("Egyetlen laphoz kapcsold ki az összefűzést.",
                                                    "Disable pairing for a single page."))
                else:
                    self.run_button.configure(state="normal")
                    if self.pairs.get() and len(batch) == 1:
                        note = text("Ez a lap külön készül el. Az Útitárs a párjával együtt mutatja, ha az megvan.",
                                    "This sheet is saved separately. The Companion shows it with its mate if available.")
                        if self.method.get() != OFFLINE:
                            note += text(" Az AI a teljes lapot szerkeszti.", " AI edits this entire page.")
                    elif self.method.get() == OFFLINE:
                        note = text("Ellenőrizd a sorrendet és a lapszéleket a készítés előtt.",
                                    "Check page order and margins before generating.")
                    elif self.pairs.get() and self.trim.get():
                        note = text("Előnézet AI nélkül. Az AI csak a gerincet javítja. Ellenőrizd majd a jelöléseket.",
                                    "Preview without AI. AI repairs only the spine. Verify the markings afterwards.")
                    else:
                        note = text("Az AI a teljes képet szerkeszti. Gerincjavításhoz kapcsold be az összefűzést "
                                    "és a szegélyjavítást.", "AI edits the full image. Enable pairing and margin "
                                    "repair for spine-only editing.")
                    self.status.configure(text=note)
        self.paint()

    def paint(self):
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if self.sample:
            thumb = self.sample.copy()
            thumb.thumbnail((max(1, w), max(1, h)))
            self.photo = ImageTk.PhotoImage(thumb, master=c)
            c.create_image(w/2, h/2, image=self.photo)
        else:
            c.create_text(w/2, h/2, text=text("Válaszd ki a beszkennelt oldalakat.", "Choose your scanned pages."),
                          fill="#dce4ee", font=("Segoe UI", 12))

    def run(self):
        if self.busy:
            self.cancel.set()
            self.run_button.configure(state="disabled")
            self.status.configure(text=text("Leállítás a folyamatban lévő térkép után…", "Stopping after this map…"))
            return
        try:
            pages = group_scans(self.pages, self.split.get())
            jobs = plan(pages, self.pairs.get(), [v.get() for v in self.numbers], self.folder)
        except PageNumberError as exc:
            self.position, field = next((i, batch.index(exc.index)) for i, batch in enumerate(self.preview_batches())
                                        if exc.index in batch)
            self.preview()
            self.status.configure(text=str(exc))
            self.number_fields[field][1].focus_set()
            return
        except (ValueError, OSError) as exc:
            messagebox.showerror(self.title(), str(exc), parent=self)
            return
        if not jobs:
            self.status.configure(text=text("Nincs számozott lap. Adj meg legalább egy oldalszámot, vagy használd a Kitöltést.",
                                            "No numbered pages. Enter at least one page number or use Fill all."))
            return
        mode = self.method.get()
        transform = enhance
        if mode == CLOUD:
            key = self.key.get().strip()
            if not key:
                try:
                    key = key_store.load()
                except OSError:
                    pass
                key = key or os.environ.get("OPENAI_API_KEY", "").strip()
            if not key or not key.isascii() or not key.isprintable() or " " in key:
                messagebox.showerror(self.title(), text("Adj meg egy OpenAI API-kulcsot.", "Enter an OpenAI API key."),
                                     parent=self)
                self.key.focus_set()
                return
            spines = sum(len(batch) == 2 for _, batch in jobs) if self.trim.get() else 0
            if spines and spines < len(jobs):
                upload = text("{} oldalpár gerincét és {} teljes lapot küldünk az OpenAI-nak.",
                              "Send {} spine areas and {} full pages to OpenAI.").format(spines, len(jobs) - spines)
            elif spines:
                upload = text("{} oldalpár gerincét és környékét küldjük az OpenAI-nak.",
                              "Send the spine area of {} spreads to OpenAI.").format(spines)
            else:
                upload = text("{} teljes térképképet küldünk az OpenAI-nak.",
                              "Send {} full map images to OpenAI.").format(len(jobs))
            question = upload + text(
                " Ez díjköteles lehet. Jogosult vagy a képek feltöltésére, és engedélyezed a küldést?",
                " Charges may apply. Do you have permission and consent to upload?")
            if not messagebox.askyesno(self.title(), question, default="no", parent=self):
                return
            self.key.delete(0, "end")
            transform = partial(openai_edit, key=key)
        elif mode == LOCAL:
            transform = local_ai
        self.busy = True
        self.cancel.clear()
        for _, entry in self.number_fields:
            entry.configure(state="disabled")
        for widget in (self.two_pass, self.join, self.crop, self.browse, self.return_button, self.arrange, self.method, self.start,
                       self.fill_button, self.key, self.back, self.forward, self.save_key_button, self.forget_button):
            widget.configure(state="disabled")
        self.run_button.configure(text=text("Leállítás", "Stop"))
        self.progress.set(0)
        self.status.configure(text=text("Feldolgozás…", "Processing…"))
        threading.Thread(target=self.process, args=(jobs, self.trim.get(), transform), daemon=True).start()
        self.after(100, self.poll)

    def process(self, jobs, trim, transform):
        count = 0
        try:
            for dest, pages in jobs:
                if self.cancel.is_set():
                    break
                build_map(dest, pages, trim, transform, spine_repair=repair_spine if transform is not enhance else None)
                count += 1
                self.events.put(("progress", count, len(jobs)))
        except Exception as exc:
            self.events.put(("error", count, str(exc)))
        else:
            self.events.put(("done", count, len(jobs)))

    def poll(self):
        while not self.events.empty():
            event, count, value = self.events.get()
            if event == "progress":
                self.progress.set(count / value)
                self.status.configure(text=text("Elkészült: {} / {}", "Completed: {} / {}").format(count, value))
                continue
            self.busy = False
            for widget in (self.two_pass, self.join, self.crop, self.browse, self.return_button, self.method, self.start):
                widget.configure(state="normal")
            self.method_changed(self.method.get())
            self.start.delete(0, "end")
            self.start.insert(0, str(next_page(self.folder)))
            self.run_button.configure(text=text("Térképek készítése", "Create maps"))
            self.preview()
            if event == "error":
                self.status.configure(text=text("{} kész. Hiba: {}", "{} completed. Error: {}").format(count, value))
            else:
                self.status.configure(text=text("{} / {} kész. A térképkezelőbe visszatérve látod az új térképeket.",
                                                "{} / {} ready. Return to the map manager to see the new maps.").format(count, value))
            return
        self.after(100, self.poll)

    def close(self):
        if self.busy:
            self.run()
        else:
            self.destroy()
