"""Private, local storybook import and proof-reading window."""

import queue
import re
import sqlite3
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from library import DATA, text
from scan_tools import Page, read_pages
from story_book import Book, LINK, NUMBER, TRIAL, targets
from story_icons import SUMMARY
from story_markup import blocks, format_rows, inspect_block
from story_ocr import incomplete_links, rescan_link, scan_book, scan_region
from story_preview import RegionReview, ScanPreview, SourceReview
from story_review import BookReview, SectionReview, unknown_blocks


class LinkReview(ctk.CTkToplevel):
    """Review the printed row before inserting a destination into the editable transcript."""

    def __init__(self, parent, row, crop, suggestion):
        super().__init__(parent)
        self.target = None
        self.title(text("Csonka lapozás javítása", "Repair incomplete link"))
        self.transient(parent)
        self.resizable(False, False)
        self.bind("<Escape>", lambda _: self.destroy())
        self.bind("<Return>", lambda _: self.accept())
        ctk.CTkLabel(self, text=row, font=("Segoe UI", 16, "bold"), anchor="w", justify="left",
                     wraplength=650).pack(fill="x", padx=20, pady=(16, 10))
        if crop is not None:
            image = ctk.CTkImage(crop.convert("RGB"), size=(650, round(650 * crop.height / crop.width)))
            ctk.CTkLabel(self, text="", image=image).pack(padx=20, pady=(0, 8))
        note = (text("Ellenőrizd a javasolt számot a képen. A módosítást a Mentés gombbal véglegesítheted.",
                     "Check the suggested number against the scan. Use Save to commit the change.")
                if suggestion else text("Nincs biztos találat. Írd be a célt a saját köteted alapján.",
                                         "No reliable match. Enter the destination from your book."))
        self.note = ctk.CTkLabel(self, text=note, anchor="w", wraplength=650, justify="left")
        self.note.pack(fill="x", padx=20)
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=20, pady=(8, 18))
        ctk.CTkLabel(bar, text=text("Célrész", "Section")).pack(side="left")
        self.entry = ctk.CTkEntry(bar, width=112, placeholder_text="1.3 / H1.3")
        self.entry.pack(side="left", padx=10)
        if suggestion:
            self.entry.insert(0, suggestion)
        ctk.CTkButton(bar, text=text("Beillesztés", "Insert"), width=116, command=self.accept).pack(side="right")
        ctk.CTkButton(bar, text=text("Mégse", "Cancel"), width=90, fg_color="transparent", border_width=1,
                      command=self.destroy).pack(side="right", padx=10)
        self.grab_set()
        self.after(100, self.entry.focus_set)

    def accept(self):
        value = self.entry.get().strip().upper().replace(",", ".")
        if not re.fullmatch(NUMBER, value):
            self.note.configure(text=text("Adj meg egy részszámot, például 1.3 vagy H1.3.",
                                          "Enter a section number, e.g. 1.3 or H1.3."))
            return
        self.target = value
        self.destroy()


class Editor(ctk.CTkFrame):
    COLORS = {"mint": ("#63d4b4", "#175749"), "blue": ("#75bcfa", "#204f79"),
              "violet": ("#c3a3ff", "#583e78"), "amber": ("#ffcb70", "#68491c"),
              "rose": ("#ff8e94", "#763b4d")}
    ROLES = {text("Összefoglaló", "Recap"): "summary", text("Történetszöveg", "Plain text"): "plain",
             text("Részcím", "Heading"): "heading",
             **{text("Választás", "Choice") + " " + letter: letter for letter in "ABCDEF"},
             text("Kudarc", "Failure"): "failure", text("Siker → cél", "Success → target"): "success",
             text("Lapozás → cél", "Go to → target"): "link", text("Vissza a hajóra", "Return to ship"): "ship"}
    STYLES = {
        **{"branch_" + letter: (bg, "#e6f2f4") for letter, bg in zip("ABCDEF",
            ("#163b39", "#253552", "#3f3052", "#463622", "#3d303a", "#243e4a"))},
        "option": (None, "#ffffff"), "header": ("#234651", "#ffce80"),
        "summary": ("#143f40", "#93e0d3"), "trial": ("#433728", "#ffd07c"),
        "failure": ("#593238", "#ffc0b4"), "normal": ("#593238", "#ffbbb0"),
        "brutal": ("#482e50", "#e6bbff"), "success": ("#164636", "#93f1ba"),
        "link": ("#1c425d", "#a1dcff"), "ship": ("#154657", "#98e9ff"),
        "shared": ("#254f55", "#95e8ec"), "broken": ("#694624", "#ffda88"), "check": (None, "#ffd07b"),
    }

    def __init__(self, parent, book, initial=None):
        super().__init__(parent, fg_color="#0c2029", corner_radius=0)
        self.book = book
        self.window = parent
        parent.title(text("Történetkötet feldolgozása", "Process storybook"))
        parent.geometry("1180x780")
        parent.minsize(800, 520)
        parent.protocol("WM_DELETE_WINDOW", self.close)
        self.pack(fill="both", expand=True)
        self.page = self.original = None
        self.busy = False
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.checked = tk.BooleanVar(self)
        top = ctk.CTkFrame(self, fg_color="#12323c", corner_radius=0)
        top.pack(fill="x")
        self.browse = ctk.CTkButton(top, text=text("PDF hozzáadása…", "Add PDF…"), command=self.choose,
                                    width=136, fg_color="#196361", hover_color="#217775")
        self.browse.pack(side="left", padx=(14, 0), pady=10)
        ctk.CTkLabel(top, text=text("Első oldalszám", "Start page")).pack(side="left", padx=10)
        self.first = ctk.CTkEntry(top, width=65)
        self.first.pack(side="left")
        self.check_button = ctk.CTkButton(top, text=text("Ellenőrzőlista", "Review book"), width=115,
                                          command=self.review_book)
        self.check_button.pack(side="left", padx=12)
        self.forward = ctk.CTkButton(top, width=40, text="›", command=lambda: self.step(1))
        self.forward.pack(side="right", padx=(0, 14))
        self.selector = ctk.CTkOptionMenu(top, width=105, values=["–"], command=self.jump)
        self.selector.pack(side="right", padx=6)
        self.back = ctk.CTkButton(top, width=40, text="‹", command=lambda: self.step(-1))
        self.back.pack(side="right")
        ctk.CTkLabel(top, text=text("Oldal", "Page")).pack(side="right", padx=10)
        self.info = ctk.CTkLabel(self, text="", text_color="#b8d4dc", anchor="w", justify="left", wraplength=755)
        self.info.pack(fill="x", padx=16, pady=(2, 4))
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=14, pady=10)
        self.review = ctk.CTkCheckBox(foot, text=text("Ellenőriztem az oldalt", "Page verified"),
                                      variable=self.checked, command=self.update_dirty)
        self.review.pack(side="left")
        self.repair_button = ctk.CTkButton(foot, text=text("Lapozás javítása…", "Repair link…"),
                                           width=138, command=self.repair)
        self.repair_button.pack(side="left", padx=(12, 8))
        self.section_button = ctk.CTkButton(foot, text=text("Rész megadása…", "Assign section…"),
                                            width=128, command=self.assign_section)
        self.section_button.pack(side="left")
        self.save_button = ctk.CTkButton(foot, text=text("Mentés", "Save"), width=102, command=self.save,
                                         fg_color="#1b7059", hover_color="#26826b")
        self.save_button.pack(side="right")
        self.view = ctk.CTkSegmentedButton(foot, values=[text("Egész", "Full"), text("Bal", "Left"),
                                                         text("Jobb", "Right")], command=self.paint)
        self.view.set(text("Egész", "Full"))
        self.view.pack(side="right", padx=14)
        tools = ctk.CTkFrame(self, fg_color="#153440")
        tools.pack(side="bottom", fill="x", padx=14)
        self.tool_buttons = []
        self.role_picker = ctk.CTkOptionMenu(tools, values=list(self.ROLES), command=self.change_role, width=146,
                                             dynamic_resizing=False, fg_color="#215365", button_color="#286276")
        self.role_picker.set(text("Sor típusa…", "Line type…"))
        self.role_picker.pack(side="left", padx=(8, 6), pady=7)
        self.tool_buttons.append(self.role_picker)

        def tool(parent, label, width, command):
            button = ctk.CTkButton(parent, text=label, width=width, command=command, fg_color="#214757",
                                   hover_color="#305f70")
            button.pack(side="left", padx=(0, 6))
            self.tool_buttons.append(button)
            return button

        tool(tools, text("Sorok egyesítése", "Join lines"), 118, lambda: self.apply_role("join"))
        ctk.CTkLabel(tools, text=text("Kiemelés", "Highlight"), text_color="#d5e6e8").pack(side="left", padx=5)
        for name, (accent, shade) in self.COLORS.items():
            button = tool(tools, "", 26, lambda c=name: self.color_selection(c))
            button.configure(fg_color=accent, hover_color=shade, height=24, corner_radius=5)
        tool(tools, text("Szín törlése", "Clear color"), 88, lambda: self.color_selection(None))
        tool(tools, text("Visszavonás", "Undo"), 90, self.undo)
        ctk.CTkButton(tools, text="?", command=self.help, width=32, fg_color="#214757").pack(side="right", padx=8)
        self.route_bar = ctk.CTkFrame(self, fg_color="transparent", height=36)
        self.route_bar.pack(side="bottom", fill="x", padx=14, pady=(4, 6))
        self.branch_info = ctk.CTkLabel(self.route_bar, text="", anchor="w", text_color="#ffce80",
                                        font=("Segoe UI", 14, "bold"))
        self.branch_info.pack(side="left", padx=(0, 8))
        self.route_buttons = []
        self.displayed_targets = None
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=14)
        body.columnconfigure((0, 1), weight=1, uniform="side")
        body.rowconfigure(0, weight=1)
        left = ctk.CTkFrame(body, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        bar = ctk.CTkFrame(left, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 6))
        self.block_picker = ctk.CTkOptionMenu(bar, values=["–"], width=175, dynamic_resizing=False,
                                              fg_color="#214757", button_color="#286276", command=self.goto_block)
        self.block_picker.pack(side="left", padx=(0, 6))
        self.tool_buttons.append(self.block_picker)
        tool(bar, text("Blokk kijelölése", "Select block"), 112, self.select_block)
        self.dirty = ctk.CTkLabel(bar, text="", text_color="#ffc36f", anchor="e")
        self.dirty.pack(side="right")
        self.editor = ctk.CTkTextbox(left, wrap="word", font=("Segoe UI", 16), undo=True, exportselection=False,
                                     fg_color="#102b35", text_color="#e1eef1", border_spacing=12,
                                     spacing1=2, spacing2=3, spacing3=2)
        self.editor.pack(fill="both", expand=True)
        widget = self.editor._textbox
        for tag, (bg, fg) in self.STYLES.items():
            widget.tag_configure(tag, foreground=fg, background=bg)
        widget.tag_configure("header", font=("Georgia", 15, "bold"), spacing1=8, spacing3=6)
        widget.tag_configure("option", font=("Segoe UI", 12, "bold"), spacing1=6)
        widget.tag_configure("check", underline=True)
        for name, (_, shade) in self.COLORS.items():
            widget.tag_configure("paint_" + name, background=shade, foreground="#ffffff")
        widget.configure(selectbackground="#36779e", inactiveselectbackground="#36779e", selectforeground="white")
        widget.tag_raise("sel")
        parent.bind("<Control-s>", self.shortcut_save, add="+")
        widget.bind("<Control-z>", self.undo)
        self.editor.bind("<ButtonRelease-1>", self.describe_branch, add="+")
        self.editor.bind("<KeyRelease>", self.describe_branch, add="+")
        self.editor.bind("<<Modified>>", self.on_edit, add="+")
        self.preview = ScanPreview(body, self.read_region, self.change_source)
        self.preview.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.reload(initial)

    def help(self):
        messagebox.showinfo(text("Szerkesztési útmutató", "Editing guide"), text(
            "A felső listában egy részhez vagy választáshoz ugorhatsz. A Blokk kijelölése a hozzá tartozó sorokat is kijelöli.\n\n"
            "A színes négyzetek a kijelölést vagy az aktuális sort emelik ki. A kézi szín csak a szerkesztőben látható. "
            "A Szín törlése visszaállítja az automatikus színezést.\n\n"
            "A Sor típusa a szöveget is módosítja. Részcímhez és lapozáshoz írd külön sorba a számot. "
            "Példák: # 1.3 [Laukat], # 2 [Asplund], # ? (ismeretlen), [könyv] (összefoglaló).\n\n"
            "Kattints egy célra a szám átírásához. Az aláhúzott cél ellenőrizendő, a ? hiányzó számot jelöl.\n\n"
            "Ctrl+Z: visszavonás    •    Ctrl+S: mentés",
            "Use the list to navigate to a section or choice. Select block includes its instructions.\n\n"
            "Highlight the selection or current line. Clear color restores automatic formatting. "
            "Only Line type changes the story structure. Enter a heading or destination number on its own line.\n\n"
            "Examples: # 1.3 [Laukat], # 2 [Asplund], # ? (unknown), [könyv] (recap).\n\n"
            "Click a target to edit it. Check underlined numbers; ? means a missing number.\n\n"
            "Ctrl+Z: undo    •    Ctrl+S: save"), parent=self.window)

    def reload(self, preferred):
        self.numbers = self.book.pages()
        self.first.configure(state="normal")
        self.first.delete(0, "end")
        self.first.insert(0, str(max(self.numbers, default=0)+1))
        self.selector.configure(values=list(map(str, self.numbers)) or ["–"])
        self.load(preferred if preferred in self.numbers else next(iter(self.numbers), None))

    def load(self, number):
        self.page = number
        self.selector.set(str(number) if number else "–")
        self.editor.configure(state="normal")
        self.editor.delete("1.0", "end")
        self.displayed_targets = None
        self.saved_marks = ()
        self.paint_history = []
        self.saved = ("", False)
        self.checked.set(False)
        self.original = None
        self.source = None
        self.other_sections = set()
        self.page_hint = ""
        if number:
            path, sheet, body, checked = self.book.page(number)
            self.saved = body, bool(checked)
            self.checked.set(bool(checked))
            self.editor.insert("1.0", body)
            self.editor._textbox.edit_reset()
            self.editor._textbox.mark_set("insert", "1.0")
            self.editor._textbox.yview_moveto(0)
            self.saved_marks = self.book.marks(number)
            self.restore_marks(self.saved_marks)
            self.other_sections = self.book.other_sections(number)
            try:
                self.source = Page(Path(path), sheet)
                self.original = self.source.read(1950)
            except Exception:
                self.original = None
        else:
            self.page_hint = text("Válaszd ki a saját magyar történetkötetedet. A felismerés helyben, internet nélkül fut.",
                                  "Choose your Hungarian storybook. Text recognition runs locally, offline.")
        self.saved_source = self.source
        self.saved_image = self.original
        self.info.configure(text=self.page_hint)
        self.editor._textbox.edit_modified(False)
        self.highlight()
        self.paint()
        self.controls()

    def on_edit(self, _event):
        if self.editor._textbox.edit_modified():
            self.editor._textbox.edit_modified(False)
            if self.saved[1] and self.contents()[0] != self.saved[0]:
                self.checked.set(False)
            self.highlight()

    def highlight(self):
        editor = self.editor._textbox
        body = editor.get("1.0", "end-1c")
        self.broken = list(incomplete_links(body))
        self.unknown = list(unknown_blocks(body))
        self.section_button.configure(state="normal" if self.unknown and not self.busy else "disabled")
        self.repair_button.configure(state="normal" if self.broken and not self.busy else "disabled")
        for tag in self.STYLES:
            editor.tag_remove(tag, "1.0", "end")

        def mark(tag, start, end):
            editor.tag_add(tag, f"1.0+{start}c", f"1.0+{end}c")

        self.blocks = list(blocks(body))
        sections = self.other_sections | {b.section for b in self.blocks if b.section not in ("", "?")}
        missing = [key for key in targets(body) if key not in sections]
        if self.page and self.info.cget("text") == self.page_hint:
            hint = text("{} rész a kötetben", "{} sections in book").format(len(sections))
            if missing:
                hint += text("   ·   Hiányzó célok itt: ", "   ·   Missing targets here: ") + ", ".join(missing)
            if self.unknown:
                hint += text("   ·   Ismeretlen szakaszcím (# ?)", "   ·   Unresolved heading (# ?)")
            if not self.original:
                hint += text("   ·   A forráskép nem elérhető.", "   ·   Scan unavailable.")
            if hint != self.page_hint:
                self.info.configure(text=hint)
                self.page_hint = hint
        self.destinations = {}
        for block in self.blocks:
            spans, self.destinations[block] = inspect_block(body, block)
            for kind, first, end in spans:
                mark(kind, first, end)
        labels = [block.label for block in self.blocks]
        if self.block_picker.cget("values") != labels:
            self.block_picker.configure(values=labels)
        for i, line in enumerate(body.splitlines(), 1):
            tag = None
            if line.startswith("#"):
                tag = "check" if "?" in line else "header"
            elif line.startswith(SUMMARY):
                tag = "summary"
            elif TRIAL.match(line) and not line.lower().startswith("kudarc"):
                tag = "trial"
            if tag:
                editor.tag_add(tag, f"{i}.0", f"{i}.end")
        for link in re.finditer(r"(?i)\b(?:lapozz|folytasd)\b", body):
            target = LINK.match(body, link.start())
            if not target:
                mark("check", link.start(), link.end())
            elif target[1].upper() not in sections:
                mark("check", target.start(1), target.end(1))
        self.describe_branch()
        self.update_dirty()

    def describe_branch(self, _event=None):
        editor = self.editor._textbox
        pos = len(editor.get("1.0", "insert"))
        self.active = next(block for block in reversed(self.blocks) if block.first <= pos)
        self.block_picker.set(self.active.label if self.page else "–")
        targets = self.destinations[self.active]
        if self.displayed_targets == targets:
            return
        self.displayed_targets = targets
        for button in self.route_buttons:
            button.destroy()
        self.route_buttons.clear()
        if not targets:
            hint = text("Kiemelés: jelölj ki szöveget, vagy válassz egy teljes blokkot.",
                        "Highlight selected text or an entire block.")
        else:
            hint = text("Cél kijelölése:", "Select target:")
        self.branch_info.configure(text=hint if self.page else "")
        for target in targets:
            bg, fg = self.STYLES[target.kind]
            button = ctk.CTkButton(self.route_bar, text=target.label, width=105, fg_color=bg, text_color=fg,
                                   hover_color="#315b6b", command=lambda t=target: self.select_range(t.first, t.end))
            button.pack(side="left", padx=(0, 6))
            if target.kind == "broken":
                button.configure(command=lambda t=target: self.fix_target(t))
            self.route_buttons.append(button)

    def fix_target(self, target):
        self.select_range(target.first, target.end)
        self.repair()

    def select_range(self, start, end):
        if self.busy or self.page is None:
            return
        editor = self.editor._textbox
        first, last = f"1.0+{start}c", f"1.0+{end}c"
        editor.focus_set()
        editor.tag_remove("sel", "1.0", "end")
        editor.tag_add("sel", first, last)
        editor.mark_set("insert", first)
        editor.see(first)
        self.describe_branch()

    def goto_block(self, label):
        block = next(b for b in self.blocks if b.label == label)
        self.select_range(block.first, block.first)

    def select_block(self):
        self.describe_branch()
        self.select_range(self.active.first, self.active.end)

    def marks(self):
        editor = self.editor._textbox
        result = []
        for color in self.COLORS:
            indices = iter(editor.tag_ranges("paint_" + color))
            result.extend((color, str(first), str(last)) for first, last in zip(indices, indices))
        return tuple(sorted(result))

    def restore_marks(self, ranges):
        editor = self.editor._textbox
        for name in self.COLORS:
            editor.tag_remove("paint_" + name, "1.0", "end")
        for color, first, last in ranges:
            if color in self.COLORS:
                editor.tag_add("paint_" + color, first, last)

    def color_selection(self, color):
        if self.busy or self.page is None:
            return
        editor = self.editor._textbox
        first, last = editor.tag_ranges("sel") or ("insert linestart", "insert lineend")
        first, last = editor.index(first), editor.index(last)
        if editor.compare(last, ">", "end-1c"):
            last = editor.index("end-1c")
        before = self.marks()
        for name in self.COLORS:
            editor.tag_remove("paint_" + name, first, last)
        if color:
            editor.tag_add("paint_" + color, first, last)
        editor.tag_remove("sel", "1.0", "end")
        editor.mark_set("insert", first)
        editor.focus_set()
        self.describe_branch()
        if self.marks() != before:
            self.paint_history.append((self.contents()[0], before))
            editor.edit_separator()
        self.update_dirty()

    def undo(self, _event=None):
        if self.page is not None and not self.busy:
            if self.paint_history and self.paint_history[-1][0] == self.contents()[0]:
                self.restore_marks(self.paint_history.pop()[1])
                self.update_dirty()
            else:
                try:
                    self.editor._textbox.edit_undo()
                except tk.TclError:
                    pass
        return "break"

    def change_role(self, label):
        self.role_picker.set(text("Sor típusa…", "Line type…"))
        self.apply_role(self.ROLES[label])

    def apply_role(self, role):
        if self.page is None or self.busy:
            return
        editor = self.editor._textbox
        if editor.tag_ranges("sel"):
            first, last = editor.index("sel.first linestart"), editor.index("sel.last -1c lineend")
        else:
            first, last = editor.index("insert linestart"), editor.index("insert lineend")
        value = editor.get(first, last)
        try:
            replacement = format_rows(value, role)
        except ValueError as exc:
            self.info.configure(text=str(exc))
            return
        if value == replacement:
            return
        # Keep a whole-row annotation when replacing OCR markers, even at a tag boundary.
        tags = [tag for tag in editor.tag_names(first) if tag.startswith("paint_")
                and editor.compare(editor.tag_prevrange(tag, first + "+1c")[1], ">=", last)]
        editor.edit_separator()
        editor.replace(first, last, replacement, tags)
        editor.edit_separator()
        editor.tag_remove("sel", "1.0", "end")
        editor.mark_set("insert", first + f"+{len(replacement)}c")
        editor.see("insert")
        editor.focus_set()
        self.checked.set(False)
        self.info.configure(text=text("A jelölés a Mesélő működését is módosítja. Ctrl+Z: visszavonás.",
                                      "This changes how the narrator interprets the text. Ctrl+Z: undo."))

    def changed(self):
        return self.contents() != self.saved or self.source != self.saved_source or self.marks() != self.saved_marks

    def update_dirty(self):
        self.dirty.configure(text=text("Nincs mentve", "Unsaved") if self.page and self.changed() else "")

    def shortcut_save(self, _event):
        if self.page and not self.busy:
            self.save()
        return "break"

    def paint(self, *_):
        self.preview.load(self.original, self.view.get())

    def change_source(self):
        if self.busy or self.page is None:
            return
        if self.source != self.saved_source:
            self.source, self.original = self.saved_source, self.saved_image
            hint = text("A forráscserét elvetetted. A szöveg nem változott.",
                        "Scan change discarded. Text unchanged.")
        else:
            path = filedialog.askopenfilename(parent=self.window, title=text("Új forráskép", "Select a scan"),
                                              filetypes=[(text("PDF vagy kép", "PDF or image"),
                                                          "*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.webp *.bmp")])
            if not path:
                return
            try:
                sources = read_pages([path])
                if not sources:
                    raise ValueError(text("A fájl nem tartalmaz oldalt.", "The file contains no pages."))
                previous = self.window.grab_current()
                dialog = SourceReview(self.window, self.page, sources)
                self.wait_window(dialog)
                if previous is not None:
                    previous.grab_set()
                if dialog.result is None:
                    return
                image = dialog.result.read(1950)
            except Exception as exc:
                messagebox.showerror(self.window.title(), str(exc), parent=self.window)
                return
            self.source, self.original = dialog.result, image
            hint = text("A kép frissült. A szöveg javításához használd a Kijelölés olvasása gombot.",
                        "Scan updated. Use Read selection to correct the text.")
        self.view.set(text("Egész", "Full"))
        self.paint()
        self.controls()
        self.info.configure(text=hint)

    def controls(self):
        ready = self.page is not None and not self.busy
        self.preview.busy = self.busy
        self.preview.controls()
        self.preview.source_state(ready, self.source != self.saved_source)
        self.update_dirty()
        self.view.configure(state="normal" if ready and self.original else "disabled")
        self.repair_button.configure(state="normal" if ready and self.broken else "disabled")
        self.section_button.configure(state="normal" if ready and self.unknown else "disabled")
        for widget in (self.selector, self.editor, self.review, self.save_button, self.check_button,
                       *self.tool_buttons, *self.route_buttons):
            widget.configure(state="normal" if ready else "disabled")
        self.first.configure(state="disabled" if self.busy else "normal")
        self.back.configure(state="normal" if ready and self.page != self.numbers[0] else "disabled")
        self.forward.configure(state="normal" if ready and self.page != self.numbers[-1] else "disabled")
        self.browse.configure(text=text("Megszakítás", "Cancel") if self.busy else text("PDF hozzáadása…", "Add PDF…"))

    def contents(self):
        return self.editor.get("1.0", "end-1c"), self.checked.get()

    def review_book(self):
        pages = self.book.transcripts()
        pages[self.page] = self.contents()[0]
        previous = self.window.grab_current()
        dialog = BookReview(self.window, pages)
        self.wait_window(dialog)
        if previous is not None:
            previous.grab_set()
        item = dialog.result
        if not item:
            return
        if item.page != self.page:
            if not self.leave():
                return
            self.load(item.page)
        if self.contents()[0] != pages[item.page]:
            self.info.configure(text=text("Az oldal megváltozott. Nyisd meg újra az ellenőrzőlistát.",
                                          "This page changed. Reopen the review list."))
            return
        editor = self.editor._textbox
        first, last = f"1.0+{item.start}c", f"1.0+{item.end}c"
        editor.focus_set()
        editor.tag_remove("sel", "1.0", "end")
        editor.tag_add("sel", first, last)
        editor.mark_set("insert", last)
        editor.see(first)
        self.describe_branch()
        if item.kind == "link":
            self.info.configure(text=text("Csonka lapozás. A Lapozás javítása gombbal újraolvashatod ezt a sort.",
                                          "Incomplete link. Use Repair link to rescan this row."))
        elif item.kind == "heading" and any(block.heading == item.line for block in self.unknown):
            self.info.configure(text=text("A Rész megadása gombbal kijelölheted, melyik szöveg tartozik ehhez a részhez.",
                                          "Use Assign section to select the lines belonging to this heading."))
        elif item.kind in ("heading", "duplicate"):
            self.info.configure(text=text("Ellenőrizd a kijelölt részcímet az eredetin. A szám elé írj # jelet.",
                                          "Check the selected heading against the scan. Prefix the number with #."))
        else:
            self.info.configure(text=text("A(z) {} célrész hiányzik. Ellenőrizd az ugrást vagy add hozzá a hiányzó oldalt.",
                                          "Section {} is missing. Check the link or add the missing page.").format(item.target))

    def assign_section(self):
        if self.busy or not self.unknown:
            return
        editor = self.editor._textbox
        line = int(editor.index("insert").split(".")[0])
        block = next((b for b in self.unknown if b.heading + len(b.lines) >= line), self.unknown[0])
        pages = self.book.transcripts()
        pages[self.page] = self.contents()[0]
        first = f"{block.heading}.0"
        last = f"{block.heading + len(block.lines)}.end"
        editor.see(first)
        previous = self.window.grab_current()
        dialog = SectionReview(self.window, pages, self.page, block)
        self.wait_window(dialog)
        if previous is not None:
            previous.grab_set()
        if not dialog.result or self.contents()[0] != pages[self.page]:
            return
        editor.tag_remove("sel", "1.0", "end")
        editor.edit_separator()
        editor.replace(first, last, dialog.result)
        editor.edit_separator()
        editor.mark_set("insert", first)
        editor.see(first)
        self.checked.set(False)
        self.info.configure(text=text("Részcím beillesztve. Mentés előtt a Ctrl+Z billentyűkkel visszavonhatod.",
                                      "Section assigned. Use Ctrl+Z to undo before saving."))

    def repair(self):
        if self.busy or not self.broken:
            return
        editor = self.editor._textbox
        cursor = len(editor.get("1.0", "insert"))
        link = next((m for m in self.broken if m.end() >= cursor), self.broken[0])
        index = f"1.0+{link.end()}c"
        row = editor.get(index + " linestart", index + " lineend")
        editor.mark_set("insert", index)
        editor.see(index)
        self.describe_branch()
        if not self.original:
            self.review_link(link, row, None, None)
            return
        self.start_read("link", rescan_link, row, (link, row))

    def read_region(self):
        if self.busy or not self.original or not self.preview.box:
            return
        editor = self.editor._textbox
        first, last = map(str, editor.tag_ranges("sel") or (editor.index("insert"), editor.index("insert")))
        if editor.compare(last, ">", "end-1c"):
            last = editor.index("end-1c")
        selected = editor.get(first, last)
        previous = selected.rstrip("\n")
        if previous != selected:
            last = editor.index(f"{last}-{len(selected)-len(previous)}c")
        lines = editor.get(first + " linestart", last + " lineend").split("\n")
        if any(line.lstrip().startswith("#") for line in lines):
            self.info.configure(text=text("A részcímet hagyd ki a kijelölésből. A címhez használd a Rész megadása gombot.",
                                          "Leave section headings out of the selection. Use Assign section for headings."))
            return
        inside_marker = lines[0].startswith(SUMMARY) and editor.compare(first, "<", f"{first} linestart+{len(SUMMARY)}c")
        if inside_marker or any(line.startswith(SUMMARY) for line in lines[1:]):
            self.info.configure(text=text("Csak az összefoglaló szövegét jelöld ki, a [könyv] jelölést hagyd meg.",
                                          "Select the recap text only, leaving the [könyv] marker in place."))
            return
        self.start_read("region", scan_region, self.preview.box, (self.page, self.contents()[0], first, last, previous))

    def start_read(self, kind, recognize, selection, context):
        self.busy = True
        self.cancel.clear()
        self.controls()
        self.repair_hint = self.info.cget("text")
        self.info.configure(text=text("A kijelölt rész felismerése helyben…", "Reading the selected area offline…"))
        source = self.source

        def work():
            try:
                result = recognize(source, selection, self.cancel.is_set)
                self.events.put((kind, (*context, *result)))
            except Exception as exc:
                self.events.put(("error", str(exc)))

        threading.Thread(target=work, daemon=True).start()
        self.after(100, self.poll)

    def review_region(self, page, draft, first, last, previous, crop, recognized):
        if self.page != page or self.contents()[0] != draft:
            return
        grab = self.window.grab_current()
        dialog = RegionReview(self.window, crop, previous, recognized)
        self.wait_window(dialog)
        if grab is not None:
            grab.grab_set()
        if not dialog.result or self.page != page or self.contents()[0] != draft:
            return
        replacement = dialog.result
        if replacement == previous:
            return
        editor = self.editor._textbox
        editor.tag_remove("sel", "1.0", "end")
        editor.edit_separator()
        editor.replace(first, last, replacement)
        editor.edit_separator()
        editor.focus_set()
        editor.see(first)
        self.checked.set(False)
        self.preview.clear()
        self.info.configure(text=text("A szöveg frissült. Mentés előtt Ctrl+Z-vel visszavonhatod.",
                                      "Text updated. Use Ctrl+Z to undo before saving."))

    def review_link(self, link, row, crop, suggestion):
        previous = self.window.grab_current()
        dialog = LinkReview(self.window, row, crop, suggestion)
        self.wait_window(dialog)
        if previous is not None:
            previous.grab_set()
        if not dialog.target or self.contents()[0] != link.string:
            return
        close = ")" if link.string[:link.start()].rstrip().endswith("(") else ""
        editor = self.editor._textbox
        editor.edit_separator()
        editor.insert(f"1.0+{link.end()}c", " " + dialog.target + close)
        editor.edit_separator()
        self.checked.set(False)
        self.info.configure(text=text("A cél beillesztve. A kötetet csak a Mentés módosítja.",
                                      "Link inserted. Save to update the book."))

    def leave(self):
        if not self.page or not self.changed():
            return True
        answer = messagebox.askyesnocancel(self.window.title(), text("Mented a módosításokat?", "Save changes?"),
                                           parent=self.window)
        return answer is False or (answer is True and self.save())

    def save(self):
        source = self.source if self.source != self.saved_source else None
        if source is not None:
            try:
                # Keep the previous reference if the new scan disappeared before saving.
                source.read(640)
            except Exception as exc:
                messagebox.showerror(self.window.title(), str(exc), parent=self.window)
                return False
        try:
            self.book.edit(self.page, *self.contents(), source=source, marks=self.marks())
        except (ValueError, sqlite3.Error) as exc:
            messagebox.showerror(self.window.title(), str(exc), parent=self.window)
            return False
        position = self.editor._textbox.index("insert")
        scroll = self.editor._textbox.yview()[0]
        self.load(self.page)
        self.editor._textbox.mark_set("insert", position)
        self.editor._textbox.yview_moveto(scroll)
        self.describe_branch()
        return True

    def step(self, amount):
        self.jump(self.numbers[self.numbers.index(self.page)+amount])

    def jump(self, value):
        if self.leave():
            self.load(int(value))
        else:
            self.selector.set(str(self.page))

    def choose(self):
        if self.busy:
            self.cancel.set()
            return
        if not self.leave():
            return
        paths = filedialog.askopenfilenames(parent=self.window, filetypes=[("PDF", "*.pdf")])
        if not paths:
            return
        try:
            first = int(self.first.get())
            if first < 1 or first > 99999:
                raise ValueError
        except ValueError:
            messagebox.showerror(self.window.title(), text("Hibás kezdőoldal.", "Invalid first page."), parent=self.window)
            return
        replace = first in self.numbers
        if replace and not messagebox.askyesno(
                self.window.title(),
                text("A(z) {}. oldal már megvan. A kézi javítások megtartásához válaszd a Forráscsere gombot "
                     "az adott oldalon.\n\nFelülírod a szöveget is egy egyoldalas PDF-ből?",
                     "Page {} already exists. Use Change scan on that page to keep manual edits."
                     "\n\nOverwrite its text as well from a single-page PDF?").format(first),
                default="no", parent=self.window):
            return
        self.cancel.clear()
        self.busy = True
        self.controls()
        threading.Thread(target=self.process, args=(paths, first, replace), daemon=True).start()
        self.after(100, self.poll)

    def process(self, paths, first, replace):
        try:
            pages = read_pages(paths)
            if not (replace and len(pages) == 1) and set(range(first, first+len(pages))).intersection(self.numbers):
                raise ValueError(text("Ezek között már van mentett oldal. Ellenőrizd az első oldalszámot.",
                                      "Pages overlap. Check your first page number."))
            results = scan_book(pages, lambda i, n: self.events.put(("progress", f"OCR   ·   {i} / {n}")),
                                self.cancel.is_set)
            if self.cancel.is_set():
                self.events.put(("cancel", None))
            else:
                self.book.add(first, pages, results, replace=replace)
                self.events.put(("done", first))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def poll(self):
        while not self.events.empty():
            kind, value = self.events.get()
            if kind == "progress":
                self.info.configure(text=value)
                continue
            self.busy = False
            if kind == "done":
                self.reload(value)
            elif kind in ("link", "region"):
                self.controls()
                self.info.configure(text=self.repair_hint)
                if not self.cancel.is_set():
                    if kind == "link":
                        self.review_link(*value)
                    else:
                        self.review_region(*value)
            else:
                self.controls()
                self.info.configure(text=value or text("Megszakítva.", "Cancelled."))
            return
        self.after(100, self.poll)

    def close(self):
        if self.busy:
            self.cancel.set()
            self.info.configure(text=text("Leállítás az aktuális oldal után…", "Stopping after current page…"))
        elif self.leave():
            self.window.destroy()


if __name__ == "__main__":
    ctk.set_appearance_mode("dark")
    root = ctk.CTk()
    Editor(root, Book(DATA))
    root.mainloop()
