"""Confirm, stop, resume and inspect a run without exposing the rest of the book."""

import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

import story_ai
import story_batch
from library import text


class BookProofreading(ctk.CTkToplevel):
    def __init__(self, parent, book, model=story_ai.MODEL):
        super().__init__(parent)
        self.book = book
        self.selected = None
        self.saved = False
        self.running = False
        self.cancel = threading.Event()
        self.events = queue.Queue()
        self.results = []
        self.title(text("A teljes kötet AI-javítása", "Proofread the entire book"))
        self.transient(parent)
        self.geometry("720x560")
        self.minsize(610, 490)
        self.configure(fg_color="#0c2029")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _: self.close())
        self.columnconfigure(0, weight=1)
        self.rowconfigure(5, weight=1)
        self.summary = ctk.CTkLabel(self, text="", font=("Segoe UI", 17, "bold"), text_color="#f6edda")
        self.summary.grid(row=0, column=0, sticky="w", padx=18, pady=(14, 2))
        ctk.CTkLabel(self, text=text(
            "Kimaradnak az üres, ellenőrzött, módosított, kézzel kiemelt és forrás nélküli oldalak.",
            "Skips blank, verified, edited and highlighted pages and unavailable scans."),
            anchor="w", text_color="#b8d4dc", wraplength=560, justify="left").grid(
                row=1, column=0, sticky="ew", padx=18)
        controls = ctk.CTkFrame(self, fg_color="#12323c")
        controls.grid(row=2, column=0, sticky="ew", padx=18, pady=10)
        self.start = ctk.CTkButton(controls, command=self.toggle, fg_color="#196361", hover_color="#217775")
        self.start.pack(side="right", padx=12, pady=12)
        self.model_picker = ctk.CTkOptionMenu(controls, values=list(story_ai.MODELS), width=142,
                                              command=self.update_price, fg_color="#215365", button_color="#286276")
        self.model_picker.set(model)
        self.model_picker.pack(side="left", padx=(12, 0))
        self.price = ctk.CTkLabel(controls, text="", text_color="#93e0d3", anchor="w", justify="left")
        self.price.pack(side="left", padx=12, pady=8)
        self.progress = ctk.CTkProgressBar(self, height=7, progress_color="#42bba5", fg_color="#214757")
        self.progress.grid(row=3, column=0, sticky="ew", padx=18)
        self.status = ctk.CTkLabel(self, text="", text_color="#e1eef1", anchor="w", justify="left", wraplength=560)
        self.status.grid(row=4, column=0, sticky="ew", padx=18, pady=6)
        panel = ctk.CTkFrame(self, fg_color="#12323c")
        panel.grid(row=5, column=0, sticky="nsew", padx=18)
        self.rows = tk.Listbox(panel, exportselection=False, activestyle="none", font=("Segoe UI", 12),
                               bg="#12323c", fg="#e1eef1", borderwidth=0, selectbackground="#236e72",
                               selectforeground="white", highlightthickness=0)
        scroll = ctk.CTkScrollbar(panel, command=self.rows.yview)
        scroll.pack(side="right", fill="y")
        self.rows.configure(yscrollcommand=scroll.set)
        self.rows.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        self.rows.bind("<Double-Button-1>", lambda _: self.inspect())
        self.rows.bind("<Return>", lambda _: self.inspect())
        self.rows.bind("<<ListboxSelect>>", self.update_selection)
        ctk.CTkLabel(self, text=text(
            "A javaslatok külön tárolódnak. A jelzett oldalakat egyenként ellenőrizd.",
            "Suggestions are stored separately. Review flagged pages individually."),
            text_color="#b8d4dc").grid(row=6, column=0, sticky="w", padx=18, pady=(8, 0))
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=7, column=0, sticky="ew", padx=18, pady=(8, 16))
        self.exit = ctk.CTkButton(footer, text=text("Bezárás", "Close"), command=self.close, width=90,
                                  fg_color="#214757")
        self.exit.pack(side="left")
        self.save = ctk.CTkButton(footer, command=self.publish, fg_color="#1b7059", hover_color="#26826b")
        self.save.pack(side="right")
        self.review = ctk.CTkButton(footer, text=text("Összehasonlítás", "Compare"), command=self.inspect,
                                    fg_color="#214757", width=124)
        self.review.pack(side="right", padx=10)
        self.refresh()
        self.grab_set()

    def refresh(self, message=""):
        try:
            self.jobs, self.results, skipped = story_batch.plan(self.book)
            self.model_picker.configure(state="normal")
            self.update_price()
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.status.configure(text=str(exc))
            for button in (self.start, self.save, self.review, self.model_picker):
                button.configure(state="disabled")
            self.results = []
            return
        count, done = len(self.jobs), len(self.results)
        self.skipped = skipped
        self.update_counts(0)
        self.start.configure(text=text("Folytatás…", "Resume…") if done and count else text("Indítás…", "Start…"),
                             state="normal" if count else "disabled")
        hint = (text("A küldéshez megerősítés szükséges.", "Sending requires confirmation.") if count else
                text("Nincs további feldolgozható oldal.", "No more eligible pages."))
        self.status.configure(text=message or hint)
        self.rows.delete(0, "end")
        self.clean = []
        for item in self.results:
            flag = story_batch.needs_review(item)
            if flag:
                label = text("Egyenként ellenőrizendő", "Review individually")
            elif item.suggestion == item.job.body:
                label = text("Nincs változás", "No changes")
            else:
                label = text("Menthető együtt", "Ready to save together")
                self.clean.append(item)
            self.rows.insert("end", text("  {}. oldal   ·   ", "  Page {}   ·   ").format(item.job.number)
                             + label + "   ·   " + item.model)
            if flag:
                self.rows.itemconfig("end", fg="#ffd888")
        if done:
            self.rows.selection_set(0)
        else:
            self.rows.insert("end", text("  Itt jelennek meg az elkészült javaslatok.",
                                         "  Completed suggestions will appear here."))
        self.update_selection()
        self.save.configure(text=text("Közös mentés ({})…", "Save together ({})…").format(len(self.clean)),
                            state="normal" if self.clean else "disabled")

    def update_price(self, _value=None):
        self.estimate = story_ai.price_range((job.body for job in self.jobs), self.model_picker.get())
        self.price.configure(text=text("Becsült hátralévő díj", "Estimated remaining cost") + "\n" + self.estimate)

    def update_counts(self, completed):
        pending, done = len(self.jobs) - completed, len(self.results) + completed
        self.summary.configure(text=text("Hátralévő: {}    ·    Elkészült: {}    ·    Kihagyva: {}",
                                         "Remaining: {}    ·    Ready: {}    ·    Skipped: {}").format(
                                             pending, done, self.skipped))
        self.progress.set(done / (pending + done) if pending + done else 0)

    def update_selection(self, _event=None):
        ready = not self.running and self.results and self.rows.curselection()
        self.review.configure(state="normal" if ready else "disabled")

    def inspect(self):
        if not self.running and self.results and self.rows.curselection():
            self.selected = self.results[self.rows.curselection()[0]]
            self.destroy()

    def toggle(self):
        if self.running:
            self.cancel.set()
            self.start.configure(state="disabled")
            self.status.configure(text=text("Leállítás az aktuális kérés után…", "Stopping after the current request…"))
            return
        prompt = text(
            "Elküldöd {} oldal képét, oldalszámát és mentett szövegét az OpenAI-nak ({})?\n\n"
            "Becsült díj: {}. Ez nem költési korlát. A folyamat leállítható, de a már elküldött kérés díjköteles lehet. "
            "A kötet szövege külön mentésig változatlan marad.\n\nCsak akkor folytasd, ha jogosult vagy a feltöltésre.",
            "Send the scans, page numbers and saved text of {} pages to OpenAI ({})?\n\n"
            "Estimated cost: {}. This is not a spending cap. You can stop, but submitted requests may be billed. "
            "The book stays unchanged until you save separately.\n\nContinue only if you have permission to upload.")
        model = self.model_picker.get()
        if not self.jobs or not messagebox.askyesno(self.title(), prompt.format(
                len(self.jobs), model, self.estimate), default="no", parent=self):
            return
        self.start_confirmed(model)

    def start_confirmed(self, model):
        """Start the displayed snapshot once its upload and cost have been approved."""
        if self.running or not self.jobs:
            return
        self.running = True
        self.cancel.clear()
        for button in (self.review, self.save, self.exit, self.model_picker):
            button.configure(state="disabled")
        self.start.configure(text=text("Leállítás", "Stop"))
        self.price.configure(text=text("Induláskori becslés", "Initial estimate") + "\n" + self.estimate)
        threading.Thread(target=self.worker, args=(model,), daemon=True).start()
        self.after(100, self.poll)

    def worker(self, model):
        try:
            story_batch.run(self.book, self.jobs, self.cancel.is_set,
                            lambda done, page: self.events.put(("progress", (done, page))), model=model)
        except Exception as exc:
            self.events.put(("error", str(exc)))
        else:
            self.events.put(("done", None))

    def poll(self):
        while not self.events.empty():
            kind, value = self.events.get_nowait()
            if kind == "progress":
                done, page = value
                self.update_counts(done)
                if page and not self.cancel.is_set():
                    self.status.configure(text=text("{}. oldal feldolgozása   ·   Kész: {} / {}",
                                                    "Processing page {}   ·   Ready: {} / {}").format(
                                                        page, done, len(self.jobs)))
                continue
            self.running = False
            self.exit.configure(state="normal")
            message = text("Leállítva. A kész javaslatok megmaradtak.", "Stopped. Completed suggestions are saved.") \
                if self.cancel.is_set() else text("A feldolgozás elkészült.", "Processing complete.")
            self.refresh(value if kind == "error" else message)
            return
        self.after(100, self.poll)

    def publish(self):
        if self.running or not self.clean:
            return
        prompt = text("Biztonsági mentés után lecseréled {} oldal szövegét? Az AI tévedhet. "
                      "A jelzett oldalak kimaradnak, egyik oldal sem lesz ellenőrzöttnek jelölve.",
                      "Back up the book and replace the text of {} pages? AI can make mistakes. "
                      "Flagged pages are excluded. No page will be marked verified.")
        if not messagebox.askyesno(self.title(), prompt.format(len(self.clean)), default="no", parent=self):
            return
        try:
            backup = story_batch.apply(self.book, self.clean)
        except (ValueError, sqlite3.Error, OSError) as exc:
            messagebox.showerror(self.title(), str(exc), parent=self)
            return
        self.saved = True
        self.refresh(text("Mentve. Biztonsági másolat: {}", "Saved. Backup: {}").format(backup))

    def close(self):
        if self.running:
            self.toggle()
        else:
            self.destroy()
