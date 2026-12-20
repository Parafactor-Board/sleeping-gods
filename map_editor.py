"""Map management, standalone from the launcher or as a dialog in the Companion."""

import tkinter as tk
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk
from PIL import Image, ImageOps, ImageTk

from library import MAPS, deleted_pages, local_pages, missing_pages, page_order, printed_numbers, restore_map, text, trash_map
from living_map import artwork_for
from map_builder import Builder, show_modal
from world import LAST_PAGE, WorldMap


class _MapControls:
    def build_manager(self, folder):
        self.folder = folder
        self.changed = False
        self.items = []
        self.image = self.photo = self.selected = None
        self.title(text("Térképek kezelése", "Manage maps"))
        height = min(850, int(self.winfo_screenheight() / self._get_window_scaling()) - 110)
        self.geometry(f"980x{max(480, height)}")
        self.minsize(680, 480)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=18, pady=(16, 6))
        ctk.CTkLabel(bar, text=text("Ellenőrzött oldalak", "Check pages")).pack(side="left", padx=(0, 12))
        self.first = ctk.CTkEntry(bar, width=60, justify="center")
        self.first.insert(0, "2")
        self.first.pack(side="left")
        ctk.CTkLabel(bar, text="–").pack(side="left", padx=6)
        self.last = ctk.CTkEntry(bar, width=60, justify="center")
        self.last.insert(0, str(LAST_PAGE))
        self.last.pack(side="left")
        for entry in (self.first, self.last):
            entry.bind("<Return>", lambda _: self.refresh())
        ctk.CTkButton(bar, text=text("Frissítés", "Refresh"), width=92, command=self.refresh).pack(
            side="left", padx=12)
        self.trash = tk.BooleanVar(self, False)
        ctk.CTkSwitch(bar, text=text("Törölt térképek", "Deleted maps"), variable=self.trash,
                      command=self.refresh).pack(side="right")
        heading = ctk.CTkFrame(self, fg_color="transparent")
        heading.pack(fill="x", padx=18, pady=(2, 8))
        self.overview = text("Világtérkép", "World map")
        self.preview = text("Előnézet", "Preview")
        self.view = ctk.CTkSegmentedButton(heading, values=[self.overview, self.preview], command=self.select)
        self.view.pack(side="right")
        self.show_world = None
        self.summary = ctk.CTkLabel(heading, text="", anchor="w", font=ctk.CTkFont(size=15, weight="bold"))
        self.summary.pack(side="left", fill="x", expand=True)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        side = ctk.CTkFrame(body, width=234)
        side.pack(side="left", fill="y", padx=(0, 12))
        side.pack_propagate(False)
        self.create_button = ctk.CTkButton(side, text=text("Térképek készítése…", "Create maps…"),
                                           height=36, command=self.create_maps)
        self.create_button.pack(fill="x", padx=10, pady=(10, 4))
        scroll = ctk.CTkScrollbar(side)
        scroll.pack(side="right", fill="y", pady=6)
        self.listbox = tk.Listbox(side, bg="#202b34", fg="#e5edf3", selectbackground="#225f89",
                                  selectforeground="white", font=("Segoe UI", 11), activestyle="none",
                                  borderwidth=0, highlightthickness=0, exportselection=False,
                                  yscrollcommand=scroll.set)
        self.listbox.pack(fill="both", expand=True, padx=(6, 0), pady=6)
        scroll.configure(command=self.listbox.yview)
        self.listbox.bind("<<ListboxSelect>>", self.select)

        detail = ctk.CTkFrame(body)
        detail.pack(side="left", fill="both", expand=True)
        bottom = ctk.CTkFrame(detail, fg_color="transparent")
        bottom.pack(side="bottom", fill="x", padx=14, pady=12)
        self.action = ctk.CTkButton(bottom, width=120, height=34, text="", command=self.change)
        self.action.pack(side="right")
        self.name = ctk.CTkLabel(bottom, text="", anchor="w", font=ctk.CTkFont(size=16, weight="bold"))
        self.name.pack(side="left", padx=(0, 12))
        self.info = ctk.CTkLabel(bottom, text="", anchor="w", justify="left", wraplength=210)
        self.info.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.world = WorldMap(detail, folder.parent / "world.jpg", self.select_row, inventory=True)
        self.processed = text("Javított kép", "Processed image")
        self.scanned = text("Szkennelt kép", "Scanned image")
        self.layer = ctk.CTkSegmentedButton(detail, values=[self.processed, self.scanned], command=self.select)
        self.layer.set(self.processed)
        self.canvas = tk.Canvas(detail, bg="#091922", width=1, height=1, highlightthickness=0)
        self.canvas.bind("<Configure>", lambda _: self.paint())
        self.view.set(self.overview if self.world.image else self.preview)
        self.refresh()

    def create_maps(self):
        start = self.selected if isinstance(self.selected, int) else None
        before = set(local_pages(self.folder))
        show_modal(self, Builder(self, self.folder, start))
        added = [Path(p) for p in local_pages(self.folder) if p not in before]
        if added:
            self.changed = True
            self.trash.set(False)
            self.selected = added[0]
        self.refresh()

    def refresh(self):
        try:
            first, last = int(self.first.get()), int(self.last.get())
            if not 1 <= first <= last <= LAST_PAGE:
                raise ValueError
        except ValueError:
            self.summary.configure(text=text("Adj meg növekvő oldaltartományt 1 és {} között.",
                                             "Enter an ascending page range from 1 to {}.").format(LAST_PAGE))
            self.action.configure(state="disabled")
            return
        deleted = self.trash.get()
        try:
            paths = deleted_pages(self.folder) if deleted else list(map(Path, local_pages(self.folder)))
        except OSError as exc:
            self.summary.configure(text=str(exc))
            self.action.configure(state="disabled")
            return
        missing = [] if deleted else missing_pages(paths, first, last)
        if deleted:
            summary = text("{} törölt térkép", "{} deleted maps").format(len(paths))
        else:
            total = last - first + 1
            summary = text("Megvan: {} / {} oldal    ·    Hiányzik: {}    ·    Összes fájl: {}",
                           "Available: {} / {} pages    ·    Missing: {}    ·    Total files: {}").format(
                               total - len(missing), total, len(missing), len(paths))
        self.summary.configure(text=summary)
        # Keep extra and unnumbered files accessible even outside the checked range.
        self.items = sorted([*paths, *missing], key=lambda item: page_order(f"{item:02d}.jpg" if isinstance(item, int)
                                                                           else item))
        self.listbox.delete(0, "end")
        for item in self.items:
            if isinstance(item, int):
                self.listbox.insert("end", text("  {}. oldal  ·  Hiányzik", "  Page {}  ·  Missing").format(item))
                self.listbox.itemconfig("end", fg="#ffbc81")
            else:
                self.listbox.insert("end", "  " + item.name)
                self.listbox.itemconfig("end", fg="#dee7ef" if deleted else "#93e2be")
        if deleted:
            self.view.pack_forget()
        else:
            self.view.pack(side="right", before=self.summary)
        index = self.items.index(self.selected) if self.selected in self.items else 0
        self.select_row(index if self.items else None)

    def show_view(self, overview):
        if self.show_world == overview:
            return
        self.show_world = overview
        if overview:
            self.canvas.pack_forget()
            self.world.pack(fill="both", expand=True, padx=14, pady=(10, 0))
        else:
            self.world.pack_forget()
            self.canvas.pack(fill="both", expand=True, padx=14, pady=(12, 0))

    def select_row(self, index):
        self.listbox.selection_clear(0, "end")
        if index is not None:
            self.listbox.selection_set(index)
            self.listbox.selection_anchor(index)
            self.listbox.activate(index)
            self.listbox.see(index)
        self.select()

    def select(self, event=None):
        selection = self.listbox.curselection()
        self.selected = self.items[selection[0]] if selection else None
        item = self.selected
        self.image = None
        deleted = self.trash.get()
        self.show_view(not deleted and self.view.get() == self.overview)
        self.action.configure(text=text("Visszaállítás", "Restore") if deleted else text("Törlés", "Delete"),
                              fg_color="#20689a" if deleted else "#a33840",
                              hover_color="#18517a" if deleted else "#852632",
                              state="normal" if isinstance(item, Path) else "disabled")
        self.info.configure(text="")
        self.layer.pack_forget()
        if item is None:
            self.name.configure(text=text("Nincs törölt térkép", "No deleted maps") if deleted else "")
            self.hint = (text("A törölt térképek itt állíthatók vissza.", "Deleted maps can be restored here.")
                         if deleted else text("Válassz egy oldalt.", "Select a page."))
        elif isinstance(item, int):
            self.name.configure(text=text("{}. oldal · Hiányzik", "Page {} · Missing").format(item))
            self.hint = text("Ehhez az oldalhoz még nincs térkép a saját atlaszban.",
                             "This page has no map in your local atlas.")
        else:
            self.name.configure(text=item.name)
        if self.show_world:
            self.world.refresh(self.items, selection[0] if selection else None)
            return
        if isinstance(item, Path):
            self.load_preview(item)
        self.paint()

    def load_preview(self, item):
        # The repaired spine is saved in the Companion's terrain layer, not the scan.
        artwork = artwork_for(item)
        if artwork:
            self.layer.pack(before=self.canvas, anchor="w", padx=14, pady=(12, 0))
        sources = [item]
        if artwork and self.layer.get() == self.processed:
            sources.insert(0, artwork / "terrain.jpg")
        for path in sources:
            try:
                with Image.open(path) as source:
                    size = source.size
                    source.thumbnail((1300, 1000), Image.Resampling.LANCZOS)
                    self.image = ImageOps.exif_transpose(source).convert("RGB")
            except (OSError, ValueError, Image.DecompressionBombError):
                if path != item:
                    self.layer.pack_forget()
                continue
            kind = text("Kép és animáció", "Image and animation") if path != item else self.scanned
            self.info.configure(text=f"{kind} · {size[0]} × {size[1]}")
            return
        self.hint = text("A kép nem olvasható.", "Cannot read this image.")

    def paint(self):
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if self.image is None:
            c.create_text(w/2, h/2, text=self.hint, fill="#dce4ee", justify="center",
                          font=("Segoe UI", 11), width=max(1, w-40))
        else:
            thumb = self.image.copy()
            thumb.thumbnail((max(1, w), max(1, h)), Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(thumb, master=c)
            c.create_image(w/2, h/2, image=self.photo)

    def change(self):
        path = self.selected
        if not isinstance(path, Path):
            return
        try:
            if self.trash.get():
                restore_map(self.folder, path)
                self.trash.set(False)
                self.selected = self.folder / path.name
            else:
                question = text("Törlöd a saját atlaszból a(z) {} térképet és a hozzá tartozó rétegeket?\n\n"
                                "A „Törölt térképek” nézetből visszaállíthatod.",
                                "Remove {} and its layers from your atlas?\n\nYou can restore it from Deleted maps.")
                if not messagebox.askyesno(self.title(), question.format(path.name), default="no", parent=self):
                    return
                trash_map(self.folder, path)
                numbers = printed_numbers(path)
                self.selected = numbers[0] if numbers else None
        except (ValueError, OSError) as exc:
            messagebox.showerror(self.title(), str(exc), parent=self)
        else:
            self.changed = True
        self.refresh()


class MapManager(_MapControls, ctk.CTk):
    def __init__(self, folder=MAPS):
        super().__init__()
        self.build_manager(folder)


class MapEditor(_MapControls, ctk.CTkToplevel):
    def __init__(self, parent, folder):
        super().__init__(parent)
        self.transient(parent)
        self.bind("<Escape>", lambda _: self.destroy())
        self.build_manager(folder)


def manage_maps(parent, folder, on_overview=None):
    editor = MapEditor(parent, folder)
    show_modal(parent, editor)
    if on_overview and editor.world.imported:
        on_overview(editor.world.image)
    return editor.changed


if __name__ == "__main__":
    ctk.set_appearance_mode("dark")
    MapManager().mainloop()
