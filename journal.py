"""The captain's log: opt-in campaign saves, player notes and manual keyword tracking."""

import sqlite3
import tkinter as tk
from tkinter import messagebox, simpledialog

import customtkinter as ctk

from campaign import Campaign, names, snapshot
from library import text
from story_art import DEEP, GOLD, PAPER, SEA, TEAL, compass
from story_cues import keyword_id


class JournalSession:
    """One live campaign and one save revision for both screens."""

    def __init__(self, atlas):
        self.base_title = atlas.title()
        self.active = None
        self.keywords = []
        self.last_state = None
        self.views = []

    def refresh(self):
        for view in self.views:
            view.refresh()


class Journal(ctk.CTkFrame):
    def __init__(self, parent, atlas, *, session=None, on_resume=None):
        super().__init__(parent, fg_color=DEEP, corner_radius=10)
        self.atlas = atlas
        self.reader = atlas.narrator
        self.book = self.reader.book
        self.session = session or JournalSession(atlas)
        self.session.views.append(self)
        self.on_resume = on_resume
        self.visited = set()
        self.caption = text("Hajónapló", "Ship's log")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=14, pady=14)
        top.columnconfigure(0, weight=1)
        self.picker = ctk.CTkOptionMenu(top, values=["–"], dynamic_resizing=False, fg_color=TEAL,
                                       button_color="#26736d", text_color=PAPER, height=32)
        self.picker.grid(row=0, column=0, sticky="ew")
        self.resume = ctk.CTkButton(top, text=text("Folytatás", "Resume"), width=108, height=32,
                                    fg_color="#23766f", hover_color="#28867d", command=self.open_selected)
        self.resume.grid(row=0, column=1, padx=8)
        self.new = ctk.CTkButton(top, text=text("Új kampány…", "New campaign…"), width=128, height=32,
                                 text_color=DEEP, fg_color=GOLD, hover_color="#ffda96", command=self.create)
        self.new.grid(row=0, column=2)
        head = ctk.CTkFrame(self, fg_color=SEA, corner_radius=9)
        head.grid(row=1, column=0, sticky="ew", padx=14)
        head.columnconfigure(1, weight=1)
        icon = ctk.CTkImage(compass(112), size=(56, 56))
        self.rose = ctk.CTkLabel(head, text="", image=icon)
        self.rose.grid(row=0, column=0, rowspan=2, padx=12, pady=10)
        self.title = ctk.CTkLabel(head, text="", anchor="w", text_color=PAPER, justify="left",
                                  font=("Georgia", 21, "bold"), wraplength=345)
        self.title.grid(row=0, column=1, sticky="ew", pady=(9, 0))
        self.summary = ctk.CTkLabel(head, text="", anchor="w", text_color=GOLD, justify="left", wraplength=350)
        self.summary.grid(row=1, column=1, sticky="ew", pady=(0, 9))
        self.leave = ctk.CTkButton(head, text=text("Kampány bezárása", "Close campaign"), width=110, fg_color=TEAL,
                                   command=self.close_campaign)
        self.leave.grid(row=0, column=2, rowspan=2, padx=14)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", padx=14, pady=12)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        for column, title in enumerate((text("Események", "Events"), text("Kulcsszavak", "Keywords"))):
            ctk.CTkLabel(body, text=title, anchor="w", font=("Segoe UI", 15, "bold"),
                         text_color=PAPER).grid(row=0, column=column, sticky="ew", pady=(0, 5))
        self.log = ctk.CTkTextbox(body, fg_color=SEA, text_color=PAPER, wrap="word", width=160, height=90,
                                  border_spacing=12, font=("Segoe UI", 17 if on_resume else 15), state="disabled")
        self.log.grid(row=1, column=0, sticky="nsew", padx=(0, 12))
        self.log.tag_config("stamp", foreground=GOLD, spacing1=6)
        self.tags = ctk.CTkScrollableFrame(body, fg_color=SEA, width=202, height=90)
        self.tags.grid(row=1, column=1, sticky="nsew")
        self.note, self.add_note = self.entry(body, 0, text("Saját jegyzet", "Add a note"), self.note_event)
        self.word, self.add_word = self.entry(body, 1, text("Új kulcsszó", "New keyword"), self.keyword)
        self.status = ctk.CTkLabel(self, text="", text_color="#a8ccc6", anchor="w", justify="left", wraplength=550)
        self.status.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 8))
        self.compact = False
        tk.Frame.bind(self, "<Configure>", self.resize, add="+")
        self.refresh()

    def resize(self, event):
        small = self._reverse_widget_scaling(event.height) < 410
        if self.compact == small:
            return
        self.compact = small
        self.picker.master.grid(pady=5 if small else 14)
        self.log.master.grid(pady=4 if small else 12)
        self.log.configure(border_spacing=5 if small else 12)
        if small:
            self.rose.grid_remove()
            self.summary.grid_remove()
            self.title.grid(padx=10, pady=4)
            self.title.configure(font=("Georgia", 16, "bold"), wraplength=0)
        else:
            self.rose.grid()
            self.summary.grid()
            self.title.grid(padx=0, pady=(9, 0))
            self.title.configure(font=("Georgia", 21, "bold"), wraplength=345)

    @property
    def active(self):
        return self.session.active

    @property
    def keywords(self):
        return self.session.keywords

    def destroy(self):
        self.session.views.remove(self)
        super().destroy()

    def entry(self, parent, column, prompt, action):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.grid(row=2, column=column, sticky="ew", padx=(0, 12 if not column else 0), pady=(8, 0))
        button = ctk.CTkButton(row, text="+", width=36, font=("Segoe UI", 18), fg_color=TEAL, command=action)
        button.pack(side="right")
        field = ctk.CTkEntry(row, placeholder_text=prompt, width=110, fg_color=SEA, text_color=PAPER,
                             border_color=TEAL, placeholder_text_color="#a8ccc6")
        field.pack(side="left", fill="x", expand=True, padx=(0, 6))
        field.bind("<Return>", lambda _: action())
        return field, button

    def refresh(self):
        choices = names(self.book)
        self.picker.configure(values=choices or ["–"], state="normal" if choices else "disabled")
        self.picker.set(self.active.name if self.active else next(iter(choices), "–"))
        self.resume.configure(state="normal" if choices else "disabled")
        for widget in (self.note, self.word, self.add_note, self.add_word, self.leave):
            widget.configure(state="normal" if self.active else "disabled")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.visited.clear()
        if self.active:
            self.atlas.title(f"{self.session.base_title}  ·  {self.active.name}")
            self.title.configure(text=self.active.name)
            for stamp, section, entry in reversed(self.active.entries()):
                self.line(stamp, section, entry)
        else:
            self.atlas.title(self.session.base_title)
            self.title.configure(text=self.caption)
            self.summary.configure(text=text("Nincs aktív kampány", "No active campaign"))
            self.log.insert("end", text(
                "Indíts új kampányt vagy folytass egy korábbit.\n\nA hajó helye, a történet és a döntések "
                "automatikusan mentődnek. A kulcsszavakat ti írhatjátok be a kártyáitok alapján.",
                "Start a campaign or resume a saved one.\n\nYour ship, story and choices are saved automatically. "
                "Enter keywords from your physical cards."))
            self.status.configure(text=text("Kampány nélkül is játszhatsz.", "You can also play without a campaign."))
        self.log.configure(state="disabled")
        self.log.yview_moveto(0)
        self.show_words()
        self.update_status()

    def update_status(self):
        if not self.active:
            return
        where = text("A hajón", "Aboard ship") if self.reader.on_ship else text("Indulás", "Departure")
        if self.reader.key:
            where = text("{}. rész", "Section {}").format(self.reader.key)
        count = text("Bejárt részek: ", "Sections visited: ") + str(len(self.visited))
        self.summary.configure(text=f"{self.reader.MODES[self.reader.mode]}  ·  {where}  ·  {count}")
        self.status.configure(text=text("Automatikusan mentve: ", "Saved automatically: ")
                              + self.active.updated[:19].replace("T", "  "))

    def line(self, stamp, section, entry):
        when = stamp[5:16].replace("T", "  ")
        if section:
            self.visited.add(section)
            when += "   ·   " + text("{}. rész", "Section {}").format(section)
        self.log.insert("1.0", entry + "\n\n", ())
        self.log.insert("1.0", when + "\n", "stamp")

    def record(self, entry=None):
        if not self.active:
            return True
        state = snapshot(self.atlas, self.keywords)
        if not entry and state == self.session.last_state:
            return True
        try:
            self.active.save(state, entry)
        except (sqlite3.Error, OSError, ValueError) as exc:
            error = text("Nincs mentve: ", "Unsaved: ") + str(exc)
            for view in self.session.views:
                view.status.configure(text=error)
            messagebox.showerror(self.caption, error, parent=self.winfo_toplevel())
            return False
        self.session.last_state = state
        for view in self.session.views:
            if entry:
                view.log.configure(state="normal")
                view.line(self.active.updated, self.reader.key, entry)
                view.log.configure(state="disabled")
                view.log.yview_moveto(0)
            view.update_status()
        return True

    def create(self):
        parent = self.winfo_toplevel()
        name = simpledialog.askstring(self.caption, text("Kampány neve:", "Campaign name:"), parent=parent)
        if name is None:
            return
        copy = False
        if self.reader.state or self.atlas.ship or self.keywords:
            copy = messagebox.askyesnocancel(self.caption, text(
                "A jelenlegi állásból induljon az új kampány?\n\nIgen: folytatás innen.\nNem: új út üres naplóval.",
                "Start from the current position?\n\nYes: continue from here.\nNo: start a fresh journey."),
                parent=parent)
            if copy is None:
                return
        voyage = Campaign(self.book, name)
        try:
            voyage.save(snapshot(self.atlas, self.keywords, fresh=not copy),
                        text("Kampány kezdete", "Campaign started"))
        except (sqlite3.Error, OSError, ValueError) as exc:
            messagebox.showerror(self.caption, str(exc), parent=parent)
            return
        self.activate(voyage.name)

    def open_selected(self):
        if self.activate(self.picker.get()):
            if self.on_resume:
                self.on_resume()
            else:
                self.atlas.tabs.set(self.atlas.story_tab if self.reader.state else self.atlas.control_tab)

    def activate(self, name):
        try:
            voyage, state, warnings = Campaign.load(self.book, name, self.atlas.pages)
        except (sqlite3.Error, OSError, ValueError) as exc:
            messagebox.showerror(self.caption, str(exc), parent=self.winfo_toplevel())
            return False
        if warnings and not messagebox.askyesno(self.caption, "\n".join(warnings[:6]) + "\n\n" +
                                               text("Így is folytatod?", "Resume anyway?"), parent=self.winfo_toplevel()):
            return False
        self.reset()
        self.atlas.ship = state["ship"]
        self.atlas.turns = state["turns"]
        if self.atlas.pages:
            self.atlas.index = state["index"] if state["index"] is not None else 0
            self.atlas.load_page()
        self.reader.mode = state["mode"]
        self.reader.mode_picker.set(self.reader.MODES[self.reader.mode])
        self.session.keywords = state["keywords"]
        self.session.active = voyage
        if state["trail"]:
            self.reader.history = state["trail"][:-1]
            self.reader.display(*state["trail"][-1], remember=False, narrate=False)
        elif self.reader.stage:
            self.reader.stage.render()
        self.session.last_state = snapshot(self.atlas, self.keywords)
        self.session.refresh()
        return True

    def reset(self):
        self.session.active = None
        self.session.last_state = None
        self.session.keywords = []
        self.reader.home()
        self.atlas.ship = None
        self.atlas.placing = False
        for view in self.session.views:
            for field in (view.word, view.note):
                if field.get():
                    field.delete(0, "end")

    def close_campaign(self):
        self.reset()
        self.atlas.clear_ship()
        self.session.refresh()

    def note_event(self):
        note = self.note.get().strip()
        if self.active and note and self.record(text("Jegyzet: ", "Note: ") + note):
            self.note.delete(0, "end")

    def keyword(self, remove=None):
        word = remove or self.word.get().strip()
        if not self.active or not word:
            return
        previous = list(self.keywords)
        if remove:
            self.keywords.remove(word)
            label = text("Kulcsszó törölve: ", "Keyword removed: ")
        else:
            if keyword_id(word) in {keyword_id(item) for item in self.keywords}:
                self.status.configure(text=text("Ez a kulcsszó már szerepel.", "Keyword already listed."))
                return
            self.keywords.append(word)
            label = text("Új kulcsszó: ", "Keyword added: ")
        if not self.record(label + word):
            self.session.keywords = previous
            return
        if not remove:
            self.word.delete(0, "end")
        self.reader.refresh_hint()
        for view in self.session.views:
            view.show_words()

    def show_words(self):
        for child in self.tags.winfo_children():
            child.destroy()
        for word in self.keywords:
            row = ctk.CTkFrame(self.tags, fg_color=TEAL)
            row.pack(fill="x", padx=3, pady=3)
            ctk.CTkButton(row, text="×", width=28, fg_color="transparent", hover_color="#843e34",
                          command=lambda w=word: self.keyword(w)).pack(side="right")
            ctk.CTkLabel(row, text=word, text_color=PAPER, wraplength=152, justify="left").pack(side="left", padx=8)
