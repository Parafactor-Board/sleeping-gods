"""Book-wide proofreading, with links back to the editable source rows."""

import re
import tkinter as tk
from dataclasses import dataclass
from difflib import SequenceMatcher

import customtkinter as ctk

from library import page_order, text
from story_book import CHOICE, HEADER, LINK, NUMBER
from story_ocr import incomplete_links


@dataclass(frozen=True)
class Finding:
    page: int
    line: int
    start: int
    end: int
    section: str
    choice: str
    kind: str
    target: str = ""

    def label(self):
        location = text("{}. oldal  ·  {}. sor", "Page {}  ·  Line {}").format(self.page, self.line)
        if self.section:
            location += "     ·     " + text("{}. rész", "Section {}").format(self.section)
            if self.choice:
                location += f" / {self.choice}"
        if self.target:
            return f"{location}    →    {self.target}"
        reason = {
            "heading": text("Ismeretlen részcím", "Unknown heading"),
            "duplicate": text("Ismétlődő részcím", "Duplicate heading"),
            "link": text("Csonka lapozás", "Incomplete link"),
        }
        return f"{location}     ·     {reason[self.kind]}"


def review_pages(pages):
    """Scan a snapshot including the current draft, without rebuilding the saved index."""
    issues, links = [], []
    headings, readable = set(), set()
    section = choice = ""
    for page, body in sorted(pages.items()):
        if page - 1 not in pages:
            section = choice = ""
        # As in the reader, an instruction can continue onto the next consecutive page.
        extended = body + "\n" + pages.get(page + 1, "").split("\n", 1)[0]
        broken = {m.start(): m.end() for m in incomplete_links(extended) if m.start() < len(body)}
        offset = 0
        for line, raw in enumerate(body.splitlines(keepends=True), 1):
            start = offset
            offset += len(raw)
            value = raw.strip()
            if not value:
                continue
            if value.startswith("#"):
                heading = HEADER.fullmatch(value)
                section = heading[1] if heading and heading[1] != "?" else ""
                choice = ""
                if not section or section in headings:
                    kind = "duplicate" if section else "heading"
                    issues.append(Finding(page, line, start, start + len(raw.rstrip()), section, "", kind))
                if section:
                    headings.add(section)
                continue
            if section:
                readable.add(section)
            option = CHOICE.match(value)
            if option:
                choice = option[1]
            for token in re.finditer(r"(?i)\b(?:lapozz|folytasd)\b", raw):
                pos = start + token.start()
                if pos in broken:
                    issues.append(Finding(page, line, pos, broken[pos], section, choice, "link"))
                    continue
                link = LINK.match(extended, pos)
                if not link or not section:
                    continue
                left, right = link.span(1) if link.end() <= len(body) else (pos, start + token.end())
                links.append(Finding(page, line, left, right, section, choice, "missing", link[1].upper()))
    return issues, [item for item in links if item.target not in readable]


@dataclass(frozen=True)
class UnknownBlock:
    heading: int  # One-based line in the editor, including the # ? marker.
    marker: str
    lines: tuple[str, ...]

    def assign(self, first, stop, key, continues=False):
        """Only insert boundaries. Keep unselected lines out of the new section."""
        if not (0 <= first < stop <= len(self.lines)) or not any(s.strip() for s in self.lines[first:stop]):
            raise ValueError(text("Jelöld ki a rész szövegét.", "Select the section text."))
        if not re.fullmatch(NUMBER, key):
            raise ValueError(text("Adj meg egy részszámot, például 1.4 vagy H1.3.",
                                  "Enter a section number, e.g. 1.4 or H1.3."))
        result = [self.marker, *self.lines]
        if continues or any(s.strip() for s in self.lines[stop:]):
            result.insert(stop + 1, "# ?")
        if any(s.strip() for s in self.lines[:first]):
            result.insert(first + 1, "# " + key)
        else:
            result[0] = self.marker.replace("?", key, 1)
        return "\n".join(result)


def unknown_blocks(body):
    rows = body.split("\n")
    headers = [i for i, row in enumerate(rows) if row.lstrip().startswith("#")]
    for start, end in zip(headers, headers[1:] + [len(rows)]):
        match = HEADER.fullmatch(rows[start].strip())
        if match and match[1] == "?" and any(row.strip() for row in rows[start+1:end]):
            yield UnknownBlock(start + 1, rows[start], tuple(rows[start+1:end]))


class PageReview(ctk.CTkToplevel):
    """Compare a single proposal. Only the editor can apply it to its draft."""

    def __init__(self, parent, page, before, after, notes):
        super().__init__(parent)
        self.result = None
        self.title(text("AI-javítás · {}. oldal", "AI proofreading · Page {}").format(page))
        self.transient(parent)
        self.geometry("980x660")
        self.minsize(650, 420)
        self.configure(fg_color="#0c2029")
        self.bind("<Escape>", lambda _: self.destroy())
        self.columnconfigure((0, 1), weight=1, uniform="draft")
        self.rowconfigure(1, weight=1)
        boxes = []
        for i, (label, body, color) in enumerate((
                (text("Jelenlegi szöveg", "Current text"), before, "#61383e"),
                (text("AI-javaslat", "AI suggestion"), after, "#19594e"))):
            ctk.CTkLabel(self, text=label, font=("Segoe UI", 16, "bold"), text_color="#e1eef1").grid(
                row=0, column=i, sticky="w", padx=16, pady=(12, 6))
            box = ctk.CTkTextbox(self, wrap="word", font=("Segoe UI", 15), fg_color="#102b35",
                                 text_color="#e1eef1", border_spacing=10)
            box.grid(row=1, column=i, sticky="nsew", padx=(16, 4) if not i else (4, 16))
            box.insert("1.0", body)
            box.tag_config("change", background=color)
            box.configure(state="disabled")
            boxes.append(box)
        for op, a, b, c, d in SequenceMatcher(None, before.split("\n"), after.split("\n"), autojunk=False).get_opcodes():
            if op != "equal":
                boxes[0].tag_add("change", f"{a+1}.0", f"{b+1}.0")
                boxes[1].tag_add("change", f"{c+1}.0", f"{d+1}.0")
        if notes:
            warnings = ctk.CTkTextbox(self, height=82, wrap="word", fg_color="#342e24", text_color="#ffd888")
            warnings.grid(row=2, column=0, columnspan=2, sticky="ew", padx=16, pady=(8, 0))
            warnings.insert("1.0", text("Ellenőrizd a képen:\n", "Check against the scan:\n") + "\n".join(notes))
            warnings.configure(state="disabled")
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=3, column=0, columnspan=2, sticky="ew", padx=16, pady=14)
        ctk.CTkButton(bar, text=text("Elvetés", "Discard"), width=88, command=self.destroy,
                      fg_color="#214757").pack(side="left")
        self.apply_button = ctk.CTkButton(bar, text=text("Átvétel a szerkesztőbe", "Use in editor"),
                                          fg_color="#1b7059", hover_color="#26826b",
                                          state="normal" if before != after else "disabled",
                                          command=lambda: self.accept(after))
        self.apply_button.pack(side="right")
        hint = (text("A kötetet csak a Mentés módosítja.", "Save to update the book.") if before != after
                else text("Nem változott a szöveg.", "No text changes."))
        ctk.CTkLabel(bar, text=hint, text_color="#b8d4dc").pack(side="right", padx=14)
        self.grab_set()

    def accept(self, value):
        self.result = value
        self.destroy()


class SectionReview(ctk.CTkToplevel):
    """Select complete printed lines; never guess a section from the list of missing links."""

    def __init__(self, parent, pages, page, block):
        super().__init__(parent)
        self.title(text("Ismeretlen részcím javítása", "Repair unknown heading"))
        self.geometry("710x520")
        self.minsize(580, 400)
        self.transient(parent)
        self.result = None
        self.block = block
        last_on_page = block.heading + len(block.lines) == pages[page].count("\n") + 1
        following = pages.get(page + 1, "").lstrip()
        self.continues = last_on_page and bool(following) and not following.startswith("#")
        self.bind("<Escape>", lambda _: self.destroy())
        self.taken = {m[1] for body in pages.values() for row in body.splitlines()
                      if (m := HEADER.fullmatch(row.strip()))}
        missing = sorted({item.target for item in review_pages(pages)[1]} - self.taken, key=page_order)
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=18, pady=(16, 6))
        ctk.CTkLabel(header, text=text("{}. oldal  ·  Ismeretlen részcím", "Page {}  ·  Unknown heading").format(page),
                     font=("Segoe UI", 17, "bold")).pack(side="left")
        ctk.CTkButton(header, text=text("Teljes blokk kijelölése", "Select entire block"),
                      command=self.select_all).pack(side="right")
        ctk.CTkLabel(self, anchor="w", justify="left", wraplength=535,
                     text=text("Jelöld ki az egy részhez tartozó sorokat. A többi szöveg a # ? jelölés alatt marad.",
                               "Select the lines of one section. Other text will remain under # ?.")).pack(
                                   fill="x", padx=18, pady=(0, 8))
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=18, pady=(6, 16))
        ctk.CTkLabel(footer, text=text("Részszám", "Section")).pack(side="left")
        self.key = ctk.CTkComboBox(footer, values=missing, width=132)
        self.key.set("")
        self.key.pack(side="left", padx=10)
        ctk.CTkButton(footer, text=text("Hozzárendelés", "Assign"), command=self.accept).pack(side="right")
        ctk.CTkButton(footer, text=text("Mégse", "Cancel"), width=80, fg_color="transparent",
                      border_width=1, command=self.destroy).pack(side="right", padx=10)
        self.note = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=530)
        self.note.pack(side="bottom", fill="x", padx=18, pady=(6, 0))
        self.preview = ctk.CTkTextbox(self, wrap="word", font=("Segoe UI", 16), exportselection=False,
                                      fg_color="#102532", text_color="#f6edda", border_spacing=12)
        self.preview.pack(fill="both", expand=True, padx=18)
        self.preview.insert("1.0", "\n".join(block.lines))
        self.preview.configure(state="disabled")
        self.preview._textbox.configure(selectbackground="#236485", inactiveselectbackground="#236485",
                                        selectforeground="white")
        self.preview.bind("<ButtonRelease-1>", self.selection, add="+")
        self.preview.bind("<KeyRelease>", self.selection, add="+")
        self.selection()
        self.grab_set()

    def select_all(self):
        self.preview.tag_add("sel", "1.0", "end-1c")
        self.selection()

    def selection(self, _event=None):
        widget = self.preview._textbox
        if not widget.tag_ranges("sel"):
            self.note.configure(text=text("A listában a hiányzó célok vannak. A számot ellenőrizd a papírkötetben.",
                                          "The list shows missing targets. Check the number in your book."))
            return 0, 0
        first = int(widget.index("sel.first").split(".")[0]) - 1
        stop = min(len(self.block.lines), int(widget.index("sel.last -1c").split(".")[0]))
        widget.tag_add("sel", f"{first+1}.0", f"{stop}.end")
        self.note.configure(text=text("Kijelölve: {}–{}. sor. A módosítást a Mentés véglegesíti.",
                                      "Selected: lines {}–{}. Use Save to commit the change.").format(
                                          self.block.heading + first + 1, self.block.heading + stop))
        return first, stop

    def accept(self):
        first, stop = self.selection()
        key = self.key.get().strip().upper().replace(",", ".")
        if key in self.taken:
            self.note.configure(text=text("Ez a részszám már szerepel a kötetben.", "This section already exists."))
            return
        try:
            self.result = self.block.assign(first, stop, key, self.continues)
        except ValueError as exc:
            self.note.configure(text=str(exc))
            return
        self.destroy()


class BookReview(ctk.CTkToplevel):
    def __init__(self, parent, pages):
        super().__init__(parent)
        self.title(text("A kötet ellenőrzése", "Review storybook"))
        self.geometry("650x420")
        self.minsize(540, 320)
        self.transient(parent)
        self.result = None
        self.bind("<Escape>", lambda _: self.destroy())
        issues, missing = review_pages(pages)
        self.repairs = text("Javítandó ({})", "Needs review ({})").format(len(issues))
        self.absent = text("Hiányzó célok ({})", "Missing links ({})").format(len(missing))
        self.groups = {self.repairs: issues, self.absent: missing}
        self.tabs = ctk.CTkSegmentedButton(self, values=list(self.groups), command=self.show)
        self.tabs.pack(fill="x", padx=18, pady=(18, 8))
        self.note = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=490)
        self.note.pack(fill="x", padx=20, pady=(0, 6))
        self.rows = ctk.CTkScrollableFrame(self)
        self.rows.pack(fill="both", expand=True, padx=18, pady=(0, 12))
        ctk.CTkButton(self, text=text("Bezárás", "Close"), width=100, command=self.destroy).pack(
            anchor="e", padx=18, pady=(0, 14))
        self.show(self.repairs if issues or not missing else self.absent)
        self.grab_set()

    def show(self, group):
        self.tabs.set(group)
        for row in self.rows.winfo_children():
            row.destroy()
        self.rows._parent_canvas.yview_moveto(0)
        note = (text("Kattints egy sorra a részcím vagy a lapozás ellenőrzéséhez.",
                     "Select a row to check its heading or incomplete link.")
                if group == self.repairs else
                text("Ezek a célrészek még nem olvashatók. Lehet, hogy egy későbbi oldalon vannak. "
                     "Kattintással a hivatkozáshoz ugorhatsz.",
                     "These destinations may be on pages not yet scanned. Select a row to see the reference."))
        self.note.configure(text=note if self.groups[group] else text("Nincs találat ebben a csoportban.",
                                                                     "No items in this group."))
        for item in self.groups[group]:
            button = tk.Button(self.rows, text=item.label(), anchor="w", justify="left", cursor="hand2",
                               font=("Segoe UI", 11), fg="#f6edda", bg="#19394b", activebackground="#27576e",
                               activeforeground="white", bd=0, relief="flat", padx=12, pady=9,
                               command=lambda selected=item: self.choose(selected))
            button.pack(fill="x", pady=2)

    def choose(self, item):
        self.result = item
        self.destroy()
