"""Local user files and the launcher's status check. No image libraries needed for discovery."""

import json
import os
import re
import tempfile
from contextlib import suppress
from pathlib import Path

ROOT = Path(os.environ.get("KERET_ROOT") or Path(__file__).resolve().parents[2])
DATA = ROOT / "userdata" / "sleeping-gods"
MAPS = DATA / "maps"
SETTINGS = DATA / "settings.json"


def text(hu, en):
    return en if os.environ.get("KERET_LANG") == "en" else hu


def page_order(path):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", Path(path).name)]


def local_pages(folder=MAPS):
    return sorted((str(p) for p in folder.glob("*") if p.is_file()
                   and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}), key=page_order)


def printed_numbers(path):
    """A spread names two specific pages, not every number between them."""
    stem = Path(path).stem
    if not re.fullmatch(r"\d{1,4}(?:-\d{1,4})?", stem):
        return ()
    return tuple(map(int, stem.split("-")))


def spread_indices(paths):
    """Group separate even/odd pages without changing the saved file indices."""
    singles = {}
    for index, path in enumerate(paths):
        numbers = printed_numbers(path)
        if len(numbers) == 1 and numbers[0] >= 2:
            singles.setdefault((Path(path).parent, numbers[0]), index)
    partners = {}
    for (folder, number), left in singles.items():
        right = singles.get((folder, number + 1))
        if number % 2 == 0 and right is not None:
            partners[left] = partners[right] = (left, right)
    return [partners.get(i, (i,)) for i in range(len(paths)) if i not in partners or i == min(partners[i])]


def missing_pages(paths, first, last):
    present = {n for path in paths for n in printed_numbers(path)}
    return [n for n in range(first, last + 1) if n not in present]


def _trash(folder):
    trash = folder / ".trash"
    if trash.is_symlink() or (trash.exists() and trash.resolve().parent != folder.resolve()):
        raise OSError(text("A törölt térképek mappája nem biztonságos.", "Invalid trash folder."))
    return trash


def deleted_pages(folder):
    trash = _trash(folder)
    return [Path(path) for group in sorted(trash.glob("map-*"), reverse=True)
            if group.is_dir() and not group.is_symlink() and group.resolve().parent == trash.resolve()
            for path in local_pages(group)]


def _move_map(source, target):
    """Move the scan last; restore its layer folder if publishing the scan fails."""
    layers = source.with_suffix("")
    destination = target.with_suffix("")
    shared_target = (not layers.exists() and any(Path(p).with_suffix("") == destination
                                                for p in local_pages(target.parent)))
    if target.exists() or target.is_symlink() or destination.is_symlink() or (destination.exists() and not shared_target):
        raise FileExistsError(text("Már létezik: {}. Nem írjuk felül.",
                                   "Already exists: {}. Will not overwrite.").format(target.name))
    shared = any(Path(p) != source and Path(p).with_suffix("") == layers for p in local_pages(source.parent))
    move_layers = (not shared and not layers.is_symlink() and layers.resolve().parent == source.parent.resolve()
                   and all((layers / name).is_file() for name in ("terrain.jpg", "scene.json")))
    if move_layers:
        layers.rename(destination)
    try:
        source.rename(target)
    except OSError:
        if move_layers:
            destination.rename(layers)
        raise


def trash_map(folder, path):
    path = Path(path)
    if path.parent != folder or str(path) not in local_pages(folder) or path.is_symlink():
        raise ValueError(text("Csak a saját atlasz térképe törölhető.", "Only local atlas maps can be deleted."))
    trash = _trash(folder)
    trash.mkdir(exist_ok=True)
    group = Path(tempfile.mkdtemp(prefix="map-", dir=trash))
    target = group / path.name
    try:
        _move_map(path, target)
    except OSError:
        with suppress(OSError):
            group.rmdir()
        raise
    return target


def restore_map(folder, path):
    path = Path(path)
    if path not in deleted_pages(folder) or path.is_symlink():
        raise ValueError(text("Nem található a törölt térkép.", "Deleted map not found."))
    _move_map(path, folder / path.name)
    with suppress(OSError):
        path.parent.rmdir()


def sync_pages(folder, pages, index, ship):
    """Don't let inserting a spread before the current one move the ship to another page."""
    current = pages[index] if pages else None
    anchor = pages[ship[0]] if ship else None
    if any(Path(p).parent != folder for p in pages):
        # A custom selection can include local pages, but must not import the whole atlas.
        pages = [p for p in pages if Path(p).parent != folder or Path(p).is_file()]
    else:
        pages = local_pages(folder)
    index = pages.index(current) if current in pages else 0
    ship = [pages.index(anchor), *ship[1:]] if anchor in pages else None
    return pages, index, ship


if __name__ == "__main__":
    count = len(local_pages())
    label = text(f"{count} saját térkép", f"{count} local map(s)") if count else text(
        "Nincs térkép – tallózd be a szkennelést", "No maps – select your scans")
    print(json.dumps({"generate": {"state": "ok" if count else "warn", "text": label}}))
