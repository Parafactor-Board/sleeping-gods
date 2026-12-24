"""Monitor placement for the map. The launcher owns the table calibration."""

import ctypes
import json
import os
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Monitor:
    device: str
    bounds: tuple
    work: tuple
    primary: bool = False


def monitors():
    if os.name != "nt":
        return []

    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("bounds", wintypes.RECT), ("work", wintypes.RECT),
                    ("flags", wintypes.DWORD), ("device", wintypes.WCHAR * 32)]

    def rect(r):
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    found = []
    user = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def collect(handle, _dc, _bounds, _data):
        info = Info()
        info.size = ctypes.sizeof(info)
        if user.GetMonitorInfoW(wintypes.HMONITOR(handle), ctypes.byref(info)):
            found.append(Monitor(info.device, rect(info.bounds), rect(info.work), bool(info.flags & 1)))
        return 1

    user.EnumDisplayMonitors(None, None, collect, 0)
    return sorted(found, key=lambda m: (not m.primary, m.bounds[:2]))


def launcher_table():
    try:
        data = json.loads(os.environ.get("KERET_TABLE_SCREEN", "{}"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) and isinstance(data.get("device"), str) else {}


class TableSettings:
    """Start with the launcher's exact pixel rectangle; follow new calibrations while running."""

    def __init__(self, root=None):
        root = Path(root or os.environ.get("KERET_ROOT") or Path(__file__).resolve().parents[2])
        self.path = root / "core" / "config.json" if (root / "core").is_dir() else root / "config.json"
        self.table = launcher_table()
        self.stamp = None
        if self.table:
            try:
                self.stamp = self.path.stat().st_mtime_ns
            except OSError:
                pass

    def current(self):
        try:
            stamp = self.path.stat().st_mtime_ns
            if stamp != self.stamp:
                config = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if isinstance(config, dict):
                    saved = config.get("table_screen")
                    if isinstance(saved, dict) and isinstance(saved.get("device"), str):
                        self.table = saved
                    else:
                        self.table = {}
                    self.stamp = stamp
        except (OSError, ValueError):
            pass  # The launcher may still be writing the file. Keep the last good calibration.
        return self.table


def visible_area(monitor, table):
    """Reapply the launcher's fractions after reconnection, a DPI change or a new resolution."""
    if monitor.device != table.get("device"):
        return monitor.bounds
    x, y, w, h = monitor.bounds
    try:
        if list(monitor.bounds) == table.get("monitor") and table.get("connected"):
            vx, vy, vw, vh = map(int, table["visible"])
            if x <= vx < vx + vw <= x + w and y <= vy < vy + vh <= y + h:
                return vx, vy, vw, vh
        insets = table.get("insets", {})
        if not isinstance(insets, dict):
            return monitor.bounds
        left, top, right, bottom = (max(0, min(0.45, float(insets.get(k, 0))))
                                    for k in ("left", "top", "right", "bottom"))
        dx, dy = round(w * left), round(h * top)
        return x + dx, y + dy, round(w * (1 - right)) - dx, round(h * (1 - bottom)) - dy
    except (KeyError, TypeError, ValueError, OverflowError):
        return monitor.bounds


def map_area(area, frame):
    """Scale within the calibrated rectangle, then position in the remaining space."""
    x, y, w, h = area
    size, horizontal, vertical = frame
    width, height = max(1, round(w * size / 100)), max(1, round(h * size / 100))
    return (x + round((w - width) * horizontal / 100),
            y + round((h - height) * vertical / 100), width, height)


def place(window, monitor, table, full, window_size, *, frame=None):
    """Use a borderless Toplevel: Tk's built-in fullscreen targets the primary display on Windows."""
    window.state("normal")
    window.overrideredirect(full)
    if monitor is None and full and frame:
        bounds = (0, 0, window.winfo_screenwidth(), window.winfo_screenheight())
        monitor = Monitor("", bounds, bounds)
    if monitor is None:
        window.attributes("-topmost", False)
        window.attributes("-fullscreen", full)
        return
    window.attributes("-fullscreen", False)
    area = visible_area(monitor, table)
    window.attributes("-topmost", full and area != monitor.bounds)
    if full and frame:
        area = map_area(area, frame)
    x, y, w, h = area
    if not full:
        wx, wy, ww, wh = monitor.work
        right, bottom = min(x + w, wx + ww), min(y + h, wy + wh)
        x, y = max(x, wx), max(y, wy)
        aw, ah = right - x, bottom - y
        w, h = min(window_size[0], max(1, aw - 32)), min(window_size[1], max(1, ah - 72))
        x, y = x + (aw - w) // 2, y + max(0, (ah - h) // 2 - 16)
    window.geometry(f"{w}x{h}+{x}+{y}")
