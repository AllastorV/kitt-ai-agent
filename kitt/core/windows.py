from __future__ import annotations

import ctypes
import os
import unicodedata
from dataclasses import dataclass
from typing import Callable, Protocol

from kitt.core.i18n import t

SNAPS = {
    "sol": "left", "left": "left",
    "sag": "right", "right": "right",
    "ust": "top", "top": "top",
    "alt": "bottom", "bottom": "bottom",
    "tam": "full", "full": "full", "max": "full",
    "sol_ust": "top_left", "top_left": "top_left",
    "sag_ust": "top_right", "top_right": "top_right",
    "sol_alt": "bottom_left", "bottom_left": "bottom_left",
    "sag_alt": "bottom_right", "bottom_right": "bottom_right",
}
WINDOW_ACTIONS = frozenset({"window_focus", "window_min", "window_max", "window_close", "window_snap", "window_list"})


def fold(text: str) -> str:
    table = str.maketrans("ıİşŞğĞüÜöÖçÇ", "iIsSgGuUoOcC")
    raw = unicodedata.normalize("NFKD", text.translate(table))
    return "".join(c for c in raw if not unicodedata.combining(c)).lower().strip()


@dataclass(frozen=True)
class WindowInfo:
    handle: int
    title: str
    process: str


class WindowBackend(Protocol):
    def list_windows(self) -> list[WindowInfo]: ...
    def focus(self, handle: int) -> None: ...
    def minimize(self, handle: int) -> None: ...
    def maximize(self, handle: int) -> None: ...
    def close(self, handle: int) -> None: ...
    def move(self, handle: int, x: int, y: int, w: int, h: int) -> None: ...
    def work_area(self, handle: int) -> tuple[int, int, int, int]: ...


def snap_rect(area: tuple[int, int, int, int], where: str) -> tuple[int, int, int, int]:
    left, top, right, bottom = area
    w, h = right - left, bottom - top
    hw, hh = w // 2, h // 2
    return {
        "left": (left, top, hw, h),
        "right": (left + hw, top, w - hw, h),
        "top": (left, top, w, hh),
        "bottom": (left, top + hh, w, h - hh),
        "full": (left, top, w, h),
        "top_left": (left, top, hw, hh),
        "top_right": (left + hw, top, w - hw, hh),
        "bottom_left": (left, top + hh, hw, h - hh),
        "bottom_right": (left + hw, top + hh, w - hw, h - hh),
    }[where]


def find_window(windows: list[WindowInfo], query: str) -> WindowInfo | None:
    q = fold(query).replace(".exe", "")
    if not q:
        return None
    for win in windows:
        if fold(win.process).replace(".exe", "") == q:
            return win
    for win in windows:
        if q in fold(win.title) or q in fold(win.process):
            return win
    words = q.split()
    for win in windows:
        hay = fold(win.title) + " " + fold(win.process)
        if words and all(w in hay for w in words):
            return win
    return None


class WindowControl:
    def __init__(self, backend: WindowBackend | None = None) -> None:
        self._backend = backend

    def _be(self) -> WindowBackend:
        if self._backend is None:
            self._backend = Win32Windows()
        return self._backend

    def foreground(self) -> WindowInfo | None:
        probe = getattr(self._be(), "foreground", None)
        return probe() if callable(probe) else None

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        backend = self._be()
        windows = backend.list_windows()
        if action == "window_list":
            names = [w.title for w in windows[:12]]
            return True, t("Açık pencereler: {names}.", names=", ".join(names)) if names else t("Açık pencere yok.")
        query, where = arg.strip(), ""
        if action == "window_snap":
            parts = arg.strip().rsplit(" ", 1)
            if len(parts) != 2 or fold(parts[1]) not in SNAPS:
                return False, t("Pencereyi nereye yaslayacağımı anlamadım. Sol, sağ, üst, alt ya da tam diyebilirsin.")
            query, where = parts[0], SNAPS[fold(parts[1])]
        win = find_window(windows, query)
        if win is None:
            return False, t("{name} adında açık pencere bulamadım.", name=query or "?")
        if action == "window_focus":
            backend.focus(win.handle)
        elif action == "window_min":
            backend.minimize(win.handle)
        elif action == "window_max":
            backend.maximize(win.handle)
        elif action == "window_close":
            backend.close(win.handle)
        else:
            backend.focus(win.handle)
            backend.move(win.handle, *snap_rect(backend.work_area(win.handle), where))
        return True, ""


class Win32Windows:
    def __init__(self) -> None:
        from ctypes import wintypes

        self._wt = wintypes
        self._user32 = ctypes.windll.user32
        self._kernel32 = ctypes.windll.kernel32

    def _process_name(self, hwnd: int) -> str:
        pid = self._wt.DWORD()
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = self._kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(520)
            size = self._wt.DWORD(len(buf))
            if self._kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value)
            return ""
        finally:
            self._kernel32.CloseHandle(handle)

    def list_windows(self) -> list[WindowInfo]:
        found: list[WindowInfo] = []
        proto = ctypes.WINFUNCTYPE(ctypes.c_bool, self._wt.HWND, self._wt.LPARAM)

        def _cb(hwnd, _lparam):
            if not self._user32.IsWindowVisible(hwnd) or self._user32.GetWindow(hwnd, 4):
                return True
            length = self._user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            self._user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if title and title not in ("Program Manager", "K.I.T.T."):
                found.append(WindowInfo(int(hwnd), title, self._process_name(hwnd)))
            return True

        self._user32.EnumWindows(proto(_cb), 0)
        return found

    def foreground(self) -> WindowInfo | None:
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = self._wt.DWORD()
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            return None
        length = self._user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title == "Program Manager":
            return None
        return WindowInfo(int(hwnd), title, self._process_name(hwnd))

    def focus(self, handle: int) -> None:
        if self._user32.IsIconic(handle):
            self._user32.ShowWindow(handle, 9)
        self._user32.keybd_event(0x12, 0, 0, 0)
        self._user32.SetForegroundWindow(handle)
        self._user32.keybd_event(0x12, 0, 2, 0)

    def minimize(self, handle: int) -> None:
        self._user32.ShowWindow(handle, 6)

    def maximize(self, handle: int) -> None:
        self._user32.ShowWindow(handle, 3)

    def close(self, handle: int) -> None:
        self._user32.PostMessageW(handle, 0x0010, 0, 0)

    def move(self, handle: int, x: int, y: int, w: int, h: int) -> None:
        self._user32.ShowWindow(handle, 9)
        self._user32.MoveWindow(handle, x, y, w, h, True)

    def work_area(self, handle: int) -> tuple[int, int, int, int]:
        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", self._wt.DWORD), ("rcMonitor", self._wt.RECT), ("rcWork", self._wt.RECT), ("dwFlags", self._wt.DWORD)]

        monitor = self._user32.MonitorFromWindow(handle, 2)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        self._user32.GetMonitorInfoW(monitor, ctypes.byref(info))
        rc = info.rcWork
        return rc.left, rc.top, rc.right, rc.bottom
