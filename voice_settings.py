"""Speech engine configuration and preview for the story reader."""

import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

import key_store
import speech
from library import text

SAME_VOICE = text("A mesélő hangja", "Same as narrator")
SAME_SPEAKER = text("Az első szereplő hangja", "Same as first speaker")
LABELS = {
    "url": text("Hangszerver címe", "Server URL"),
    "models_dir": text("Hangmodellek mappája", "Voice model folder"),
    "region": text("Régió", "Region"),
    "model": text("Modell", "Model"),
}


class VoiceSettings(ctk.CTkToplevel):
    def __init__(self, parent, profiles):
        super().__init__(parent)
        self.profiles = profiles
        self.engine = profiles.engine
        self.process = self.job = None
        self.title(text("Mesélő – Hangok", "Narrator – Voices"))
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.grab_set()
        self.speeds = tk.DoubleVar(self)
        self.consent = tk.BooleanVar(self)
        self.key = tk.StringVar(self)
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=(18, 12))
        ctk.CTkLabel(header, text=text("Hangmotor", "Speech engine"), font=("Segoe UI", 17, "bold")).pack(side="left")
        self.engines = ctk.CTkOptionMenu(header, width=280, values=list(speech.ENGINES.values()),
                                         command=self.change)
        self.engines.pack(side="right")
        self.engines.set(speech.ENGINES[self.engine])
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=20, pady=(8, 18))
        self.test = ctk.CTkButton(footer, width=112, command=self.preview)
        self.test.pack(side="left")
        self.save_button = ctk.CTkButton(footer, text=text("Mentés", "Save"), width=110, command=self.save)
        self.save_button.pack(side="right")
        ctk.CTkButton(footer, text=text("Mégse", "Cancel"), fg_color="transparent", border_width=1,
                      width=94, command=self.close).pack(side="right", padx=10)
        self.status = ctk.CTkLabel(self, anchor="w", justify="left", wraplength=495, text="")
        self.status.pack(side="bottom", fill="x", padx=22)
        self.form = ctk.CTkFrame(self)
        self.form.pack(fill="x", padx=18, pady=(0, 6))
        self.form.columnconfigure(1, weight=1)
        self.build()

    def change(self, label):
        self.stop()
        self.engine = next(name for name, title in speech.ENGINES.items() if title == label)
        self.build()

    def build(self):
        height = {"windows": 392, "piper": 436, "openai_compat": 574}.get(self.engine, 532)
        self.geometry(f"630x{height}")
        for child in self.form.winfo_children():
            child.destroy()
        cfg = self.profiles.get(self.engine)
        self.fields = {}
        self.key.set("")
        self.consent.set(cfg.get("consent", False))
        self.speeds.set(cfg["speed"])
        self.status.configure(text="")

        def label(row, title):
            ctk.CTkLabel(self.form, text=title).grid(row=row, column=0, padx=(14, 8), pady=6, sticky="w")

        def extra(row, title, command):
            button = ctk.CTkButton(self.form, text=title, width=95, command=command)
            button.grid(row=row, column=2, padx=(0, 14), pady=6)
            return button

        for name, title in LABELS.items():
            if name not in cfg:
                continue
            row = len(self.fields)
            label(row, title)
            var = self.fields[name] = tk.StringVar(self, cfg[name])
            if name == "url":
                var.trace_add("write", self.server_changed)
            span = 1 if name == "models_dir" else 2
            ctk.CTkEntry(self.form, textvariable=var).grid(row=row, column=1, columnspan=span, sticky="ew",
                                                          padx=(0, 14), pady=6)
            if name == "models_dir":
                self.browse_button = extra(row, text("Tallózás…", "Browse…"), self.browse)
        if self.engine not in speech.LOCAL:
            label(2, text("API-kulcs / jelszó", "API key / password"))
            ctk.CTkEntry(self.form, textvariable=self.key, show="•", exportselection=False).grid(
                row=2, column=1, padx=(0, 14), pady=6, sticky="ew")
            self.forget_button = extra(2, text("Kulcs törlése", "Forget key"), self.forget)
            note = text("Mentéskor a kulcs a Windows kulcstárába kerül. Üresen a mentett kulcs érvényes.",
                        "Save stores the key in Windows Credential Manager. Leave blank to reuse it.")
            if self.engine == "openai":
                note += text(" A térképkészítővel közös OpenAI-kulcs.", " Shared with the map builder.")
            if self.engine in speech.CUSTOM:
                note += text(" A kulcs opcionális, és csak ehhez a címhez tartozik.",
                             " The key is optional and specific to this URL.")
            ctk.CTkLabel(self.form, text=note, wraplength=485, anchor="w", justify="left").grid(
                row=3, column=0, columnspan=3, sticky="ew", padx=14, pady=(0, 6))
        label(4, text("Mesélő", "Narrator"))
        self.voice = ctk.CTkComboBox(self.form, values=[])
        self.voice.set(cfg["voice"])
        self.voice.grid(row=4, column=1, padx=(0, 14), sticky="ew")
        self.refresh = extra(4, text("Frissítés", "Refresh"), self.fetch)
        label(5, text("Első szereplő", "First speaker"))
        self.dialogue = ctk.CTkComboBox(self.form, values=[SAME_VOICE])
        self.dialogue.set(cfg["dialogue_voice"] or SAME_VOICE)
        self.dialogue.grid(row=5, column=1, padx=(0, 14), pady=6, sticky="ew")
        label(6, text("Második szereplő", "Second speaker"))
        self.reply = ctk.CTkComboBox(self.form, values=[SAME_SPEAKER])
        self.reply.set(cfg["reply_voice"] or SAME_SPEAKER)
        self.reply.grid(row=6, column=1, padx=(0, 14), pady=6, sticky="ew")
        if self.engine == "piper":
            self.trio = extra(6, text("Három hang", "Three voices"), self.assign_trio)
        label(7, text("Beszédtempó", "Speech rate"))
        self.rate = ctk.CTkLabel(self.form, text=f"{self.speeds.get():.0%}")
        self.rate.grid(row=7, column=2, padx=(0, 14))
        ctk.CTkSlider(self.form, variable=self.speeds, from_=.7, to=1.2, number_of_steps=10,
                      command=lambda speed: self.rate.configure(text=f"{speed:.0%}")).grid(
                          row=7, column=1, sticky="ew", padx=(0, 14), pady=8)
        ctk.CTkLabel(self.form, text=text("A szereplők a gondolatjellel kezdődő megszólalásoknál váltják egymást.",
                                          "The speakers alternate on dialogue lines starting with a dash."),
                     anchor="w", justify="left", wraplength=550).grid(
                         row=8, column=0, columnspan=3, sticky="ew", padx=14)
        if self.engine in speech.LOCAL:
            note = text("Helyi felolvasás. A szöveg a gépen marad.", "Offline speech. Text stays on this PC.")
            if self.engine == "piper":
                note = text("Helyi felolvasás. Üres mappamezővel a Gyűrűk Ura hangjait is használhatod.",
                            "Offline speech. Leave the folder blank to include voices from Lord of the Rings.")
            ctk.CTkLabel(self.form, text=note, justify="left", wraplength=550).grid(
                row=9, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 6))
        else:
            ctk.CTkCheckBox(self.form, variable=self.consent,
                            text=text("Engedélyezem a szöveg küldését. A felolvasás díjköteles lehet.\n"
                                      "Engedély nélkül a Windows-hang marad aktív.",
                                      "Allow sending text to this service. Charges may apply.\n"
                                      "Without permission the Windows voice will be used.")).grid(
                                          row=9, column=0, columnspan=3, sticky="w", padx=14, pady=8)
        self.buttons()
        if self.engine in speech.LOCAL or self.engine == "openai":
            self.fetch()

    def server_changed(self, *_):
        self.stop()
        self.consent.set(False)
        self.key.set("")
        self.voice.configure(values=[])
        self.dialogue.configure(values=[SAME_VOICE])
        self.dialogue.set(SAME_VOICE)
        self.reply.configure(values=[SAME_SPEAKER])
        self.reply.set(SAME_SPEAKER)

    def assign_trio(self):
        choices = sorted(self.voice.cget("values"), key=lambda name: not name.startswith("hu"))
        # Keep existing choices where possible and fill only duplicate or unset roles.
        missing = []
        for field in (self.voice, self.dialogue, self.reply):
            if field.get() in choices:
                choices.remove(field.get())
            else:
                missing.append(field)
        for field in missing:
            if field is self.dialogue:
                choices.sort(key=lambda name: not name.startswith("hu_HU-imre-"))
            field.set(choices.pop(0))

    def browse(self):
        path = filedialog.askdirectory(parent=self)
        if path:
            self.fields["models_dir"].set(path)
            self.fetch()

    def settings(self):
        values = {k: v.get() for k, v in self.fields.items()}
        dialogue = self.dialogue.get().strip()
        values["dialogue_voice"] = "" if dialogue == SAME_VOICE else dialogue
        reply = self.reply.get().strip()
        values["reply_voice"] = "" if reply == SAME_SPEAKER else reply
        return speech.profile(self.engine, dict(values, voice=self.voice.get(), speed=self.speeds.get(),
                                                 consent=self.consent.get()))

    def buttons(self, busy=False):
        state = "disabled" if busy else "normal"
        self.engines.configure(state="disabled" if self.process else "normal")
        for button in (self.refresh, self.save_button):
            button.configure(state=state)
        if self.engine == "piper":
            self.browse_button.configure(state=state)
            self.trio.configure(state=state if len(self.voice.cget("values")) >= 3 else "disabled")
        elif self.engine not in speech.LOCAL:
            self.forget_button.configure(state=state)
        self.test.configure(text=text("Leállítás", "Stop") if self.process else text("Hangpróba", "Test voice"),
                            state="normal" if self.process else state)

    def fetch(self):
        try:
            engine, cfg, key = self.engine, self.settings(), self.key.get()
            if engine not in speech.LOCAL and engine != "openai":
                speech.check_consent(engine, cfg)
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return
        self.buttons(True)
        self.status.configure(text=text("Hangok keresése…", "Loading voices…"))
        # A late result from a previous server must not populate a different profile.
        results = self.results = queue.Queue()

        def load():
            try:
                result = speech.voices(engine, cfg, key)
                results.put((result, ""))
            except speech.VoiceError as exc:
                results.put(([], str(exc)))
            except Exception:
                results.put(([], text("A hanglista nem érhető el. Ellenőrizd a beállításokat, vagy írd be a hang nevét.",
                                       "Voice list unavailable. Check your settings or enter a voice manually.")))

        threading.Thread(target=load, daemon=True).start()
        self.job = self.after(80, self.poll_list)

    def poll_list(self):
        if self.results.empty():
            self.job = self.after(80, self.poll_list)
            return
        self.job = None
        choices, error = self.results.get()
        self.voice.configure(values=choices)
        for field, default in ((self.dialogue, SAME_VOICE), (self.reply, SAME_SPEAKER)):
            field.configure(values=[default, *choices])
            if choices and self.engine in speech.LOCAL and field.get() not in choices:
                field.set(default)
        if choices and self.voice.get() not in choices:
            self.voice.set(next((v for v in choices if v.startswith("hu")), choices[0]))
        self.buttons()
        self.status.configure(text=error or text("{} elérhető hang", "{} voices available").format(len(choices)))

    def preview(self):
        if self.process:
            self.stop()
            return
        try:
            cfg = self.settings()
            sample = speech.REPLY_SAMPLE if cfg["reply_voice"] else speech.SAMPLE
            self.process = speech.start(self.engine, cfg, sample, self.key.get())
        except (OSError, ValueError) as exc:
            self.status.configure(text=str(exc))
            return
        self.status.configure(text=text("Hangpróba…", "Testing voice…"))
        self.buttons(True)
        self.job = self.after(150, self.poll)

    def poll(self):
        if self.process.poll() is None:
            self.job = self.after(150, self.poll)
            return
        self.job = None
        message = speech.error(self.process, self.engine) if self.process.returncode else text("Kész.", "Done.")
        self.stop()
        self.status.configure(text=message)

    def stop(self):
        if self.job:
            self.after_cancel(self.job)
            self.job = None
        if self.process:
            speech.close(self.process)
            self.process = None
        self.status.configure(text="")
        self.buttons()

    def forget(self):
        prompt = text("Törlöd a mentett kulcsot a Windowsból?", "Remove the saved key from Windows?")
        if self.engine == "openai":
            prompt += text("\nA térképkészítő is ezt használja.", "\nThe map builder also uses this key.")
        if not messagebox.askyesno(self.title(), prompt, default="no", parent=self):
            return
        try:
            key_store.forget(speech.credential(self.engine, self.settings()))
        except (ValueError, OSError):
            self.status.configure(text=text("A kulcs törlése sikertelen.", "Could not remove the key."))
            return
        self.key.set("")
        self.status.configure(text=text("A mentett kulcs törölve.", "Saved key removed."))

    def save(self):
        try:
            cfg = self.settings()
            if self.engine != "windows" and cfg.get("consent", True) and not cfg["voice"]:
                raise ValueError(text("Válassz hangot.", "Choose a voice."))
            if self.engine not in speech.LOCAL and self.key.get().strip():
                key_store.save(self.key.get().strip(), speech.credential(self.engine, cfg))
            self.profiles.save(self.engine, cfg)
        except (OSError, ValueError) as exc:
            self.status.configure(text=str(exc))
            return
        self.close()

    def close(self):
        self.destroy()

    def destroy(self):
        self.stop()
        self.key.set("")
        super().destroy()
