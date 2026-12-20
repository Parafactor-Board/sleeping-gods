"""Player-directed reader. Choices, cards, tests and combat stay at the table."""

import re
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

import displays
import speech
from library import text
from story_book import (Book, FAILURE, RETURN, SUCCESS, condition, failure_modes, parts, routes, shared_penalty,
                        spoken, spoken_rule, summary, targets, trial_break)
from story_cues import requirement
from story_window import JumpPad, StoryWindow, fill_passage
from voice_settings import VoiceSettings


class Narrator(ctk.CTkFrame):
    MODES = {"normal": text("Normál", "Normal"), "brutal": text("Brutális", "Brutal")}

    def __init__(self, parent, folder, table_settings=None, *, helm=None):
        super().__init__(parent, fg_color="transparent")
        self.book = Book(folder)
        self.helm = helm
        self.pending_trip = None
        self.profiles = speech.Profiles(folder)
        self.sound = None
        self.journal = None
        self.decision = None
        self.table_settings = table_settings or displays.TableSettings()
        self.mode_path = self.book.path.with_name("game_mode.txt")
        try:
            saved = self.mode_path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            saved = ""
        self.mode = saved if saved in self.MODES else "normal"
        self.stage = None
        self.pad = self.ship_pad = None
        self.options = []
        self.process = self.job = None
        self.key = self.page = None
        self.history = []
        self.state = None
        self.message = self.recap = ""
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=(2, 10))
        ctk.CTkLabel(bar, text=text("Rész", "Section")).pack(side="left")
        self.entry = ctk.CTkEntry(bar, width=80, placeholder_text="3.1")
        self.entry.pack(side="left", padx=8)
        self.entry.bind("<Return>", lambda _: self.open_entry())
        ctk.CTkButton(bar, text=text("Megnyitás", "Open"), width=92,
                      command=self.open_entry).pack(side="left")
        self.back = ctk.CTkButton(bar, text=text("Vissza", "Back"), width=72, command=self.undo)
        self.back.pack(side="left", padx=8)
        self.jump_button = ctk.CTkButton(bar, text=text("Ugrás", "Jump"), width=72, command=self.jump)
        self.jump_button.pack(side="left")
        ctk.CTkButton(bar, text=text("Kötet kezelése…", "Edit book…"), width=132,
                      command=self.edit).pack(side="right")
        ctk.CTkButton(bar, text=text("Hangok…", "Voices…"), width=78,
                      command=self.voices).pack(side="right", padx=(0, 8))
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(side="bottom", fill="x", pady=(10, 0))
        self.play = ctk.CTkButton(foot, text=text("Felolvasás", "Read aloud"), width=110, command=self.read)
        self.play.pack(side="left")
        self.brief = ctk.CTkButton(foot, text=text("Röviden", "Recap"), width=86,
                                   command=lambda: self.read(brief=True))
        self.brief.pack(side="left", padx=(8, 0))
        self.stop_button = ctk.CTkButton(foot, text=text("Leállítás", "Stop"), width=90,
                                         command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        self.auto_read = ctk.CTkCheckBox(foot, text=text("Automatikus felolvasás", "Read automatically"),
                                         command=self.change_auto_read)
        self.auto_read.pack(side="left", padx=(4, 8))
        if self.profiles.auto_read:
            self.auto_read.select()
        self.status = ctk.CTkLabel(foot, text="", anchor="e", wraplength=252, justify="right")
        self.status.pack(side="right", fill="x", expand=True)
        # CTkLabel.bind also watches its inner text, whose width changes when it wraps.
        tk.Frame.bind(self.status, "<Configure>", lambda event: self.status.configure(
            wraplength=max(80, min(252, self.status._reverse_widget_scaling(event.width) - 6))), add="+")
        title_bar = ctk.CTkFrame(self, fg_color="transparent")
        title_bar.pack(fill="x", pady=(0, 6))
        self.stage_button = ctk.CTkButton(title_bar, text=text("Külön ablak", "Player window"),
                                          width=114, command=self.open_stage)
        self.stage_button.pack(side="right", padx=(8, 0))
        self.mode_picker = ctk.CTkSegmentedButton(title_bar, values=list(self.MODES.values()),
                                                 command=self.change_mode)
        self.mode_picker.set(self.MODES[self.mode])
        self.mode_picker.pack(side="right", padx=(8, 0))
        self.heading = ctk.CTkLabel(title_bar, text="", anchor="w", justify="left", font=("Segoe UI", 17, "bold"))
        self.heading.pack(side="left", fill="x", expand=True)
        title_bar.bind("<Configure>", lambda event: self.heading.configure(wraplength=max(190, event.width-305)))
        self.actions = ctk.CTkScrollableFrame(self, height=145, fg_color="transparent")
        self.body = ctk.CTkTextbox(self, wrap="word", font=("Segoe UI", 17), spacing2=4, spacing3=5,
                                   fg_color="#102532", text_color="#f6edda", border_spacing=14)
        self.body.pack(fill="both", expand=True)
        self.body.tag_config("summary", foreground="#ffd078")
        for tag, color in (("trial", "#ffcc82"), ("cost", "#ff9c89"), ("quest", "#d8bdff"),
                           ("reward", "#8fe2a5"), ("keyword", "#88e6df"), ("hint", "#88e6df")):
            self.body.tag_config(tag, foreground=color)
        self.home()

    def change_auto_read(self):
        enabled = bool(self.auto_read.get())
        if not enabled:
            self.stop()
        try:
            self.profiles.save_auto_read(enabled)
        except OSError as exc:
            messagebox.showwarning(text("A beállítás mentése sikertelen", "Could not save preference"),
                                   str(exc), parent=self.winfo_toplevel())

    def change_mode(self, label):
        self.mode = next(key for key, name in self.MODES.items() if name == label)
        self.mode_picker.set(label)
        try:
            self.mode_path.parent.mkdir(parents=True, exist_ok=True)
            self.mode_path.write_text(self.mode, encoding="utf-8")
        except OSError as exc:
            messagebox.showwarning(text("A mód mentése sikertelen", "Could not save mode"),
                                   str(exc), parent=self.stage or self.winfo_toplevel())
        if self.state:
            self.display(*self.state, remember=False, narrate=False)
        elif self.stage:
            self.stage.render()
        if self.journal is not None:
            self.journal.record(text("Játékmód: ", "Mode: ") + label)

    def open_stage(self):
        if self.stage is None:
            self.stage = StoryWindow(self)
        self.stage.deiconify()
        self.stage.lift()
        self.stage.focus_set()
        return self.stage

    def home(self):
        self.key = self.page = None
        self.entry.delete(0, "end")
        self.history.clear()
        self.state = None
        self.choice_title = ""
        self.heading.configure(text=text("Mesélő", "Narrator"))
        self.status.configure(text="")
        self.show(text("A hajón a helyszín számával irányíthatod a hajót. A történetben az Ugrás gombbal "
                       "a hajó mozgatása nélkül válthatsz részt.\n\n"
                       "A próbatételeket és a harcokat az asztalon játsszátok le.",
                       "Aboard ship, enter a location number to sail. In a story, use Jump to change sections "
                       "without moving the ship.\n\nResolve tests and combat at the table.") if self.book.pages()
                  else text("A Kötet kezelése gombbal add hozzá a saját történetköteted PDF-jét.",
                            "Use Edit book to import your own storybook PDF."), "")
        if self.helm is not None:
            self.action(text("A hajóra", "Board ship"), self.board_ship)
        if self.stage:
            self.stage.render()

    def edit(self):
        from story_editor import Editor
        self.stop()
        dialog = ctk.CTkToplevel(self)
        Editor(dialog, self.book, self.page)
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        self.wait_window(dialog)
        if self.on_ship:
            self.history.clear()
            self.display(*self.state, remember=False, narrate=False)
        elif self.key and self.book.story(self.key):
            self.open(self.key, narrate=False)
        else:
            self.home()
        if self.journal is not None:
            self.journal.record()

    def open(self, key, follow=False, *, notify=True, narrate=True, event=None):
        key = key.strip().upper().replace(",", ".")
        story = self.book.story(key)
        if not story or not story[1]:
            if notify:
                messagebox.showinfo(text("Hiányzó rész", "Missing section"),
                                    text("A(z) {} rész nincs a kötetben. Ellenőrizd a számot vagy a papírkötetet.",
                                         "Section {} is missing. Check the number or the printed book.").format(key[:25]),
                                    parent=self.stage if self.stage and self.stage.full else self.winfo_toplevel())
            return False
        if not follow:
            self.history.clear()
        self.display(key, story[1], remember=follow, narrate=narrate, event=event)
        return True

    def jump(self, host=None):
        host = host or self
        if host.ship_pad is not None:
            self.pad = host.ship_pad
            self.pad.focus_set()
        elif self.pad is None or not self.pad.winfo_exists():
            self.pad = JumpPad(host, self.jump_to)
        return self.pad

    def open_entry(self):
        key = self.entry.get().strip()
        if self.on_ship and self.helm and key.isdecimal() and len(key) <= 4:
            self.ship_pad.value = key
            self.ship_pad.update_value()
            self.ship_pad.press("✓")
        else:
            self.open(key, True)

    def jump_to(self, key):
        return self.open(key, follow=True, notify=False, event=text("Kézi ugrás", "Manual jump"))

    def navigate_ship(self, pad):
        key = pad.value
        if not self.helm or not key.isdecimal():
            return self.jump_to(key)
        self.helm.prepare()
        self.finish_trip(pad, key)
        return True

    def finish_trip(self, pad, key):
        if self.pending_trip:
            self.after_cancel(self.pending_trip)
            self.pending_trip = None
        if not self.on_ship or not pad.winfo_exists() or pad.value != key:
            return
        if not self.helm.ready():
            pad.notice(text("Helyszínek keresése…", "Finding locations…"))
            self.pending_trip = self.after(100, self.finish_trip, pad, key)
            return
        error = self.helm.sail(key)
        if self.open(key, follow=True, notify=False, event=text("Helyszín megnyitása", "Open location")):
            if error:
                self.status.configure(text=text("A hajó nem mozdult. ", "Ship did not move. ") + error)
            return
        if error:
            pad.notice(error, error=True)
            return
        # A partially scanned book must not prevent travel on the physical board.
        self.entry.delete(0, "end")
        for host in (self, self.stage):
            if host and host.ship_pad:
                host.ship_pad.value = ""
                host.ship_pad.update_value()
                host.ship_pad.notice(text("Cél: {} · A rész még nincs a kötetben.",
                                          "Destination: {} · Section not imported.").format(key))

    def sync_ship_pad(self, host, area):
        if self.on_ship and host.ship_pad is None:
            host.ship_pad = JumpPad(host, lambda _: self.navigate_ship(host.ship_pad),
                                    area=area, prompt=self.current_body)
        elif not self.on_ship and host.ship_pad is not None:
            host.ship_pad.destroy()
            host.ship_pad = None

    @property
    def on_ship(self):
        # Home has no history entry; boarding is a real, reversible navigation step.
        return self.state is not None and self.key is None

    def board_ship(self):
        self.display(None, "")

    def display(self, key, passage, choice_title="", *, remember=True, narrate=True, event=None):
        if remember and self.state:
            self.history.append(self.state)
        self.state = key, passage, choice_title
        self.choice_title = choice_title
        self.key = key
        self.entry.delete(0, "end")
        if self.on_ship:
            self.page = None
            self.heading.configure(text=text("A hajón", "Aboard ship"))
            self.status.configure(text="")
            if self.helm:
                self.helm.prepare()
            self.show(text("A hajón vagytok.\nÍrjátok be a helyszín számát, majd nyomjátok meg a pipát.",
                           "You are aboard the ship.\nEnter the location number and press the check mark."), "")
        else:
            self.show_section(key, passage, choice_title)
        if self.stage:
            self.stage.render()
        if self.journal is not None and narrate:
            label = event or self.decision or choice_title or (
                text("Vissza a hajóra", "Return to ship") if self.on_ship else text("Helyszín megnyitása", "Open location"))
            self.journal.record(label)
        if narrate and self.auto_read.get() and self.message.strip():
            self.read()

    def show_section(self, key, passage, choice_title):
        self.page, _, checked = self.book.story(key)
        self.entry.insert(0, key)
        self.status.configure(text=text("Ellenőrzött szöveg", "Verified") if checked else
                              text("Ellenőrizetlen OCR · vesd össze a kötettel", "Unverified OCR · check the book"))
        heading = text("{}. rész   ·   {}. oldal", "Section {}   ·   Page {}").format(key, self.page)
        author = self.book.author(key)
        if author:
            heading += "   ·   " + author
        self.heading.configure(text=choice_title or heading)
        self.present(key, passage)
        # Only the visible branch can offer a return, never a yet-unrevealed option.
        if RETURN.search(self.current_body):
            self.action(text("Vissza a hajóra", "Return to the ship"), self.board_ship)

    def present(self, key, passage):
        if not passage:
            self.show(text("Ellenőrizd a folytatást a kötetben.", "Check the printed book for the next step."), "")
            return
        gate = condition(passage)
        if gate:
            rule, remaining = gate
            self.show(rule, spoken_rule(rule))
            target = targets(rule)[0]
            yes, no = text("Megvan", "We have it"), text("Nincs meg", "We don't have it")
            if self.requirement and self.requirement.excluded:
                yes, no = no, yes
            elif not self.requirement:
                yes, no = text("A feltétel teljesül", "Condition met"), text("Nem teljesül", "Not met")
            self.action(yes, lambda: self.open(target, True))
            self.action(no, lambda: self.display(key, remaining))
            return
        body, choices = parts(passage)
        pause = trial_break(body)
        modes = failure_modes(body)
        if modes:
            before = re.split(r"(?im)^Kudarc\s*:", body, maxsplit=1)[0].rstrip()
            if self.mode == "brutal":
                target, rule = modes.brutal, modes.brutal_rule
            else:
                target, rule = modes.normal, modes.normal_rule
            self.show((before + "\nKudarc: " + rule).strip(), spoken(before))
            if modes.success:
                self.action(f"{SUCCESS}  →  {modes.success}", lambda: self.open(modes.success, True), SUCCESS)
            else:
                self.action(SUCCESS + text(" · cél megadása…", " · enter section…"), None, SUCCESS)
            self.action(f"{FAILURE}  →  {target}", lambda: self.open(target, True), FAILURE)
            return
        if pause:
            before, after = pause
            penalty = shared_penalty(after) if "KÜZDELEM" not in before else None
            if penalty and penalty[1]:
                cost, _ = penalty
                self.show(before + "\n" + cost, spoken(before))
                remaining = passage[len(before):].lstrip()[len(cost):].strip()
                for outcome in (SUCCESS, FAILURE):
                    self.action(outcome, lambda: self.display(key, remaining), outcome)
                return
            self.show(before, spoken(before))
            label = (text("A küzdelem lezajlott", "Combat resolved") if "KÜZDELEM" in before
                     else text("A próba lezajlott", "Test resolved"))
            self.action(label, lambda: self.display(key, passage[len(before):].strip()))
            return
        self.show(body, "\n".join(filter(None, [spoken(body), *(label for label, _ in choices)])))
        for title, detail in choices:
            self.action(title, lambda t=title, d=detail: self.choose(t, d))
        for label, target in routes(body):
            self.action(f"{label}  →  {target}", lambda t=target: self.open(t, True), label)

    def choose(self, title, detail):
        if not detail and RETURN.search(title):
            self.board_ship()
            return
        # A separate confirmation screen leaves room to check costs and keywords.
        self.display(self.key, detail, title)

    def undo(self):
        if self.history:
            self.display(*self.history.pop(), remember=False, event=text("Visszalépés", "Back"))

    def journal_hint(self):
        if not self.requirement:
            return ""
        words = self.journal.keywords if self.journal and self.journal.active else None
        return self.requirement.hint(words)

    def refresh_hint(self):
        """Changing a keyword is not navigation: keep narration, choices and history intact."""
        hint = self.journal_hint()
        if hint == self.hint:
            return
        self.hint = hint
        fill_passage(self.body, self.current_body, hint=hint)
        if self.stage:
            fill_passage(self.stage.body, self.current_body, self.choice_title, hint)
            self.stage.layout_page()

    def show(self, body, message):
        self.stop()
        self.current_body = body
        self.requirement = requirement(body) if self.key else None
        self.hint = self.journal_hint()
        if self.sound:
            visible = f"{self.choice_title}\n{body}" if self.key else ""
            self.sound.passage(visible, self.on_ship)
        self.options.clear()
        self.message = message
        self.recap = summary(body)
        self.play.configure(state="normal" if message else "disabled")
        self.brief.configure(state="normal" if self.recap else "disabled")
        self.back.configure(state="normal" if self.history else "disabled")
        fill_passage(self.body, body, hint=self.hint)
        self.sync_ship_pad(self, self.body)
        for widget in self.actions.winfo_children():
            widget.destroy()
        self.actions.pack_forget()
        self.actions._parent_canvas.yview_moveto(0)

    def action(self, label, command, outcome=None):
        # Both the controller and the player window use this command. Log only if navigation succeeds.
        if command:
            original = command

            def command():
                self.decision = label
                try:
                    return original()
                finally:
                    self.decision = None

        self.options.append((label, command, outcome))
        if not self.actions.winfo_children():
            self.actions.pack(side="bottom", fill="x", pady=(6, 0), before=self.body)
        button = tk.Button(self.actions, text=label, command=command or self.jump, anchor="w", justify="left",
                           bg="#205779", fg="white", activebackground="#3178a3", activeforeground="white",
                           font=("Segoe UI", 11), padx=12, pady=6, relief="flat", cursor="hand2")
        button.pack(fill="x", pady=2)
        button.bind("<Configure>", lambda event: button.configure(wraplength=max(160, event.width-36)))

    def voices(self):
        self.stop()
        self.wait_window(VoiceSettings(self, self.profiles))

    def read(self, brief=False):
        self.stop()
        engine = self.profiles.engine
        try:
            self.process = speech.start(engine, self.profiles.get(engine), self.recap if brief else self.message)
        except (OSError, ValueError) as exc:
            messagebox.showerror(text("Felolvasás", "Read aloud"), str(exc), parent=self.winfo_toplevel())
            return
        if self.sound:
            self.sound.speaking(True)
        self.play.configure(state="disabled")
        self.brief.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.job = self.after(200, self.poll)

    def poll(self):
        self.job = None
        if self.process.poll() is None:
            self.job = self.after(200, self.poll)
            return
        error = speech.error(self.process, self.profiles.engine) if self.process.returncode else None
        self.stop()
        if error:
            messagebox.showerror(text("Felolvasás", "Read aloud"), error, parent=self.winfo_toplevel())

    def stop(self):
        if self.job:
            self.after_cancel(self.job)
            self.job = None
        if self.process:
            speech.close(self.process)
            self.process = None
            if self.sound:
                self.sound.speaking(False)
        self.play.configure(state="normal" if self.message else "disabled")
        self.brief.configure(state="normal" if self.recap else "disabled")
        self.stop_button.configure(state="disabled")

    def destroy(self):
        if self.pending_trip:
            self.after_cancel(self.pending_trip)
        self.stop()
        super().destroy()
