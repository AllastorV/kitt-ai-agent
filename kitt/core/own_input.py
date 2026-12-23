from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Iterator

from kitt.core.i18n import t
from kitt.core.screen_control import (
    _EXTENDED_VK, MAX_WHEEL_NOTCHES, WHEEL_NOTCHES, WHEEL_STEP, ScreenMap, Win32Input, parse_combo,
)

NEW_WINDOW_S = 8.0
FRESH_S = 15.0
FLUSH_MS = 1500
_LEFT_KEYS = {0x10: 0xA0, 0x11: 0xA2, 0x12: 0xA4}
_MODIFIERS = frozenset(_LEFT_KEYS)
_WIN = 0x5B
_ALT = 0x12
_CTRL = 0x11
_SYSTEM_COMBOS = (frozenset({_ALT, 0x09}), frozenset({_ALT, 0x10, 0x09}), frozenset({_CTRL, 0x1B}), frozenset({_ALT, 0x1B}))
_LEFT = (0x0201, 0x0202, 0x0203, 0x0001)
_RIGHT = (0x0204, 0x0205, 0x0206, 0x0002)
_CAPTION_COMMANDS = {8: 0xF020, 9: 0xF030, 20: 0xF060}
_BLOCKED_HITS = frozenset({2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 15, 16, 17})
_DEAF_CLASSES = frozenset({
    "ApplicationFrameWindow", "Windows.UI.Core.CoreWindow", "ApplicationFrameInputSinkWindow",
    "Windows.UI.Input.InputSite.WindowClass", "Microsoft.UI.Content.DesktopChildSiteBridge",
})


class InputRefused(Exception):
    pass


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND), ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT),
    ]


class _BitmapInfo(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _load():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    hwnd, point = wintypes.HWND, wintypes.POINT
    for dll, name, res, args in (
        (user32, "PostMessageW", wintypes.BOOL, [hwnd, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]),
        (user32, "SendMessageTimeoutW", ctypes.c_ssize_t, [
            hwnd, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_ssize_t)]),
        (user32, "GetForegroundWindow", hwnd, []),
        (user32, "GetAncestor", hwnd, [hwnd, wintypes.UINT]),
        (user32, "GetWindow", hwnd, [hwnd, wintypes.UINT]),
        (user32, "WindowFromPoint", hwnd, [point]),
        (user32, "ChildWindowFromPointEx", hwnd, [hwnd, point, wintypes.UINT]),
        (user32, "ScreenToClient", wintypes.BOOL, [hwnd, ctypes.POINTER(point)]),
        (user32, "GetWindowRect", wintypes.BOOL, [hwnd, ctypes.POINTER(wintypes.RECT)]),
        (user32, "GetWindowThreadProcessId", wintypes.DWORD, [hwnd, ctypes.POINTER(wintypes.DWORD)]),
        (user32, "GetGUIThreadInfo", wintypes.BOOL, [wintypes.DWORD, ctypes.POINTER(_GuiThreadInfo)]),
        (user32, "GetClassNameW", ctypes.c_int, [hwnd, wintypes.LPWSTR, ctypes.c_int]),
        (user32, "IsWindow", wintypes.BOOL, [hwnd]),
        (user32, "IsChild", wintypes.BOOL, [hwnd, hwnd]),
        (user32, "IsWindowEnabled", wintypes.BOOL, [hwnd]),
        (user32, "IsWindowVisible", wintypes.BOOL, [hwnd]),
        (user32, "IsIconic", wintypes.BOOL, [hwnd]),
        (user32, "IsHungAppWindow", wintypes.BOOL, [hwnd]),
        (user32, "ShowWindow", wintypes.BOOL, [hwnd, ctypes.c_int]),
        (user32, "SetFocus", hwnd, [hwnd]),
        (user32, "AttachThreadInput", wintypes.BOOL, [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]),
        (user32, "GetWindowDC", wintypes.HDC, [hwnd]),
        (user32, "ReleaseDC", ctypes.c_int, [hwnd, wintypes.HDC]),
        (user32, "PrintWindow", wintypes.BOOL, [hwnd, wintypes.HDC, wintypes.UINT]),
        (gdi32, "CreateCompatibleDC", wintypes.HDC, [wintypes.HDC]),
        (gdi32, "CreateCompatibleBitmap", wintypes.HBITMAP, [wintypes.HDC, ctypes.c_int, ctypes.c_int]),
        (gdi32, "SelectObject", wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ]),
        (gdi32, "DeleteObject", wintypes.BOOL, [wintypes.HGDIOBJ]),
        (gdi32, "DeleteDC", wintypes.BOOL, [wintypes.HDC]),
        (gdi32, "GetDIBits", ctypes.c_int, [
            wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]),
        (kernel32, "OpenProcess", wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]),
        (kernel32, "CloseHandle", wintypes.BOOL, [wintypes.HANDLE]),
        (kernel32, "GetProcessTimes", wintypes.BOOL, [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4),
    ):
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = res, args
    return user32, gdi32, kernel32


@dataclass(frozen=True)
class WindowId:
    handle: int
    pid: int
    born: int


def pack_point(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def key_lparam(vk: int, scan: int, up: bool, alt: bool) -> int:
    value = 1 | (scan & 0xFF) << 16 | (0x01000000 if vk in _EXTENDED_VK else 0) | (0x20000000 if alt else 0)
    value |= 0xC0000000 if up else 0
    return ctypes.c_int32(value).value


def is_system_combo(codes: list[int]) -> bool:
    return _WIN in codes or frozenset(codes) in _SYSTEM_COMBOS


def is_system_arg(arg: str) -> bool:
    try:
        return is_system_combo(parse_combo(arg))
    except ValueError:
        return False


@dataclass(frozen=True)
class WindowMap(ScreenMap):
    handle: int = 0
    size: tuple[int, int] = (0, 0)
    rect_of: Callable[[int], tuple[int, int, int, int]] | None = None

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        left, top, right, bottom = self.rect_of(self.handle)
        if (right - left, bottom - top) != self.size:
            raise InputRefused(t("Pencerenin boyutu değişti, yeniden bakmam gerekiyor."))
        return round(x * self.scale) + left, round(y * self.scale) + top


class OwnInput:
    def __init__(
        self,
        enabled: Callable[[], bool] = lambda: True,
        stop: Callable[[], bool] = lambda: False,
        shared: Win32Input | None = None,
    ) -> None:
        self._enabled = enabled
        self._stop = stop
        self._shared = shared or Win32Input(stop)
        self._lock = threading.RLock()
        self._target: WindowId | None = None
        self._child = 0
        self._spot: tuple[int, int] | None = None
        self._before: tuple[set[int], int, float, Callable[[int], bool]] | None = None
        self._user32, self._gdi32, self._kernel32 = _load()

    def enabled(self) -> bool:
        return bool(self._enabled())

    def _pid(self, hwnd: int) -> int:
        pid = wintypes.DWORD()
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def _identify(self, hwnd: int) -> WindowId | None:
        pid = self._pid(hwnd) if hwnd else 0
        if not pid or pid == os.getpid():
            return None
        handle = self._kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return WindowId(hwnd, pid, 0)
        times = [wintypes.FILETIME() for _ in range(4)]
        try:
            ok = self._kernel32.GetProcessTimes(handle, *(ctypes.byref(item) for item in times))
        finally:
            self._kernel32.CloseHandle(handle)
        return WindowId(hwnd, pid, times[0].dwHighDateTime << 32 | times[0].dwLowDateTime if ok else 0)

    def _root(self, hwnd: int) -> int:
        return int(self._user32.GetAncestor(hwnd, 2) or 0) if hwnd else 0

    def _class(self, hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(256)
        self._user32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def rect(self, hwnd: int) -> tuple[int, int, int, int]:
        box = wintypes.RECT()
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(box)):
            raise InputRefused(t("Çalıştığım pencere kapandı."))
        return box.left, box.top, box.right, box.bottom

    def _tops(self) -> list[int]:
        found: list[int] = []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def collect(hwnd, _lparam):
            if self._user32.IsWindowVisible(hwnd):
                found.append(int(hwnd))
            return True

        self._user32.EnumWindows(proto(collect), 0)
        return found

    def foreground(self) -> int:
        hwnd = int(self._user32.GetForegroundWindow() or 0)
        return hwnd if hwnd and self._pid(hwnd) != os.getpid() else 0

    def bind(self, hwnd: int) -> bool:
        target = self._identify(self._root(hwnd))
        with self._lock:
            self._target, self._child, self._spot, self._before = target, 0, None, None
        if target is not None and self._user32.IsIconic(target.handle):
            self._user32.ShowWindow(target.handle, 4)
        return target is not None

    @property
    def target(self) -> WindowId | None:
        return self._target if self.enabled() else None

    def resume(self, target: WindowId) -> bool:
        return self._identify(target.handle) == target and self.bind(target.handle)

    def release(self) -> None:
        with self._lock:
            self._target, self._child, self._spot, self._before = None, 0, None, None

    def expect_window(self, matches: Callable[[int], bool]) -> None:
        with self._lock:
            self._target, self._child, self._spot = None, 0, None
            self._before = (set(self._tops()), self.foreground(), time.monotonic(), matches)

    def _fresh_window(self) -> int:
        with self._lock:
            before, self._before = self._before, None
        if before is None or time.monotonic() - before[2] > FRESH_S:
            return 0
        known, front, started, matches = before
        while time.monotonic() - started < NEW_WINDOW_S and not self._stop():
            for hwnd in self._tops():
                left, top, right, bottom = self.rect(hwnd) if self._user32.IsWindow(hwnd) else (0, 0, 0, 0)
                if hwnd not in known and not self._user32.GetWindow(hwnd, 4) and right - left > 60 and bottom - top > 60:
                    if self._user32.GetWindowTextLengthW(wintypes.HWND(hwnd)) and self._pid(hwnd) != os.getpid():
                        return hwnd
            now = self.foreground()
            if now and (now != front or time.monotonic() - started > 2.0) and matches(now):
                return now
            time.sleep(0.1)
        raise InputRefused(t("Açılan pencereyi göremedim, adını söyle."))

    def pick(self, point: tuple[int, int] | None = None, handle: int = 0) -> int:
        if not self.enabled():
            return 0
        if self.leased():
            return self.window()
        hwnd = handle or self._fresh_window()
        if not hwnd and point is not None:
            hwnd = int(self._user32.WindowFromPoint(wintypes.POINT(*point)) or 0)
        hwnd = hwnd or self.foreground()
        return self.window() if hwnd and self.bind(hwnd) else 0

    def leased(self) -> bool:
        return self.enabled() and self._target is not None

    def _live(self) -> WindowId:
        target = self._target
        if target is None:
            raise InputRefused(t("Çalışacağım pencereyi bulamadım."))
        if not self._user32.IsWindow(target.handle) or self._identify(target.handle) != target:
            self.release()
            raise InputRefused(t("Çalıştığım pencere kapandı."))
        if self._user32.IsHungAppWindow(target.handle):
            raise InputRefused(t("Pencere yanıt vermiyor."))
        return target

    def window(self) -> int:
        target = self._target
        if target is None or not self._user32.IsWindow(target.handle):
            return 0
        if not self._user32.IsWindowEnabled(target.handle):
            popup = int(self._user32.GetWindow(target.handle, 6) or 0)
            if popup and popup != target.handle and self._user32.IsWindowVisible(popup):
                return popup
        return target.handle

    def surfaces(self) -> list[int]:
        target = self._target
        if target is None:
            return []
        out = []
        for hwnd in self._tops():
            if hwnd == target.handle or (
                self._pid(hwnd) == target.pid
                and (self._class(hwnd) == "#32768" or int(self._user32.GetAncestor(hwnd, 3) or 0) == target.handle)
            ):
                out.append(hwnd)
        return out

    def _surface_at(self, x: int, y: int) -> int:
        for hwnd in self.surfaces():
            left, top, right, bottom = self.rect(hwnd)
            if left <= x < right and top <= y < bottom:
                return hwnd
        raise InputRefused(t("Bu nokta çalıştığım pencerenin dışında."))

    def _deepest(self, hwnd: int, x: int, y: int) -> int:
        while True:
            point = wintypes.POINT(x, y)
            self._user32.ScreenToClient(hwnd, ctypes.byref(point))
            child = int(self._user32.ChildWindowFromPointEx(hwnd, point, 0x0007) or 0)
            if not child or child == hwnd:
                return hwnd
            hwnd = child

    def _post(self, hwnd: int, message: int, wparam: int, lparam: int) -> None:
        if not self._user32.PostMessageW(hwnd, message, wparam, lparam):
            raise InputRefused(t("Bu pencere girdimi kabul etmiyor; yönetici olarak çalışıyor olabilir."))

    def _send(self, hwnd: int, message: int, wparam: int = 0, lparam: int = 0) -> int | None:
        result = ctypes.c_ssize_t()
        ok = self._user32.SendMessageTimeoutW(hwnd, message, wparam, lparam, 0x0002, FLUSH_MS, ctypes.byref(result))
        return result.value if ok else None

    def _hear(self, hwnd: int) -> None:
        if self._class(hwnd) in _DEAF_CLASSES:
            raise InputRefused(t("Bu uygulama arka planda fare ve klavye almıyor. Düğmeyi adıyla söyle ya da ayarlardan kendi faremi kapat."))

    @contextmanager
    def _attached(self, hwnd: int) -> Iterator[None]:
        thread = self._user32.GetWindowThreadProcessId(hwnd, None)
        mine = self._kernel32.GetCurrentThreadId()
        joined = bool(self._user32.AttachThreadInput(mine, thread, True))
        try:
            yield
        finally:
            if joined:
                self._user32.AttachThreadInput(mine, thread, False)

    def _aim(self, x: int, y: int) -> tuple[int, int]:
        self._live()
        surface = self._surface_at(x, y)
        hwnd = self._deepest(surface, x, y)
        hit = self._send(surface, 0x0084, 0, pack_point(x, y))
        if hwnd == surface and hit in _CAPTION_COMMANDS:
            return surface, _CAPTION_COMMANDS[hit]
        if hwnd == surface and hit in _BLOCKED_HITS:
            raise InputRefused(t("Pencerenin çerçevesini ya da menü çubuğunu kendi faremle tutamıyorum."))
        self._hear(hwnd)
        return hwnd, 0

    def _client(self, hwnd: int, x: int, y: int) -> int:
        point = wintypes.POINT(x, y)
        self._user32.ScreenToClient(hwnd, ctypes.byref(point))
        return pack_point(point.x, point.y)

    def _press(self, x: int | None, y: int | None, button: tuple[int, int, int, int], count: int = 1) -> None:
        with self._lock:
            if x is None or y is None:
                if self._spot is None:
                    raise InputRefused(t("Nereye tıklayacağımı söyle."))
                x, y = self._spot
            hwnd, command = self._aim(x, y)
            if command:
                self._post(hwnd, 0x0112, command, pack_point(x, y))
                return
            down, up, double, held = button
            where = self._client(hwnd, x, y)
            self._post(hwnd, 0x0200, 0, where)
            for i in range(count):
                self._post(hwnd, double if i % 2 else down, held, where)
                self._post(hwnd, up, 0, where)
            self._child, self._spot = hwnd, (x, y)

    def click(self, x: int | None = None, y: int | None = None) -> None:
        self._press(x, y, _LEFT)

    def double_click(self, x: int | None = None, y: int | None = None) -> None:
        self._press(x, y, _LEFT, 2)

    def right_click(self, x: int | None = None, y: int | None = None) -> None:
        self._press(x, y, _RIGHT)

    def hover(self, x: int, y: int) -> None:
        with self._lock:
            hwnd, command = self._aim(x, y)
            if not command:
                self._post(hwnd, 0x0200, 0, self._client(hwnd, x, y))
            self._spot = (x, y)

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 12) -> None:
        with self._lock:
            hwnd, command = self._aim(x1, y1)
            if command:
                raise InputRefused(t("Pencerenin çerçevesini ya da menü çubuğunu kendi faremle tutamıyorum."))
            last = self._client(hwnd, x1, y1)
            self._post(hwnd, 0x0200, 0, last)
            self._post(hwnd, 0x0201, 1, last)
            try:
                for i in range(1, steps + 1):
                    if self._stop():
                        break
                    last = self._client(hwnd, round(x1 + (x2 - x1) * i / steps), round(y1 + (y2 - y1) * i / steps))
                    self._post(hwnd, 0x0200, 1, last)
                    time.sleep(0.01)
            finally:
                self._post(hwnd, 0x0202, 0, last)
            self._child, self._spot = hwnd, (x2, y2)

    def scroll(self, direction: str, notches: int = WHEEL_NOTCHES) -> None:
        with self._lock:
            self._live()
            window = self.window()
            left, top, right, bottom = self.rect(window)
            x, y = self._spot or ((left + right) // 2, (top + bottom) // 2)
            if not (left <= x < right and top <= y < bottom):
                x, y = (left + right) // 2, (top + bottom) // 2
            hwnd = self._deepest(window, x, y)
            self._hear(hwnd)
            if self._class(window).startswith("Chrome_WidgetWin"):
                seen = self._visible_point(window, x, y)
                if seen is None and direction in ("left", "right"):
                    raise InputRefused(t("Bu pencere tamamen kapalıyken yana kaydıramıyorum."))
                if seen is None:
                    self._tap(self._only_child(window, "renderwidgethost") or hwnd, 0x21 if direction == "up" else 0x22)
                    return
                x, y = seen
                hwnd = self._only_child(window, "renderwidgethost") or hwnd
            amount = WHEEL_STEP * max(1, min(MAX_WHEEL_NOTCHES, notches))
            sign = 1 if direction in ("up", "right") else -1
            self._post(hwnd, 0x0200, 0, self._client(hwnd, x, y))
            message = 0x020E if direction in ("left", "right") else 0x020A
            self._post(hwnd, message, (sign * amount & 0xFFFF) << 16, pack_point(x, y))

    def _keyboard(self) -> int:
        self._live()
        window = self.window()
        if self._child and self._user32.IsWindow(self._child) and self._root(self._child) == window:
            hwnd = self._child
        else:
            info = _GuiThreadInfo(cbSize=ctypes.sizeof(_GuiThreadInfo))
            thread = self._user32.GetWindowThreadProcessId(window, None)
            self._user32.GetGUIThreadInfo(thread, ctypes.byref(info))
            if not info.hwndFocus and window != self.foreground():
                with self._attached(window):
                    self._user32.SetFocus(window)
                    self._send(window, 0)
                    self._user32.GetGUIThreadInfo(thread, ctypes.byref(info))
            hwnd = int(info.hwndFocus or 0)
            if not hwnd or self._root(hwnd) != window:
                hwnd = window
            if hwnd == window:
                hwnd = self._only_child(window, "edit") or window
        self._hear(hwnd)
        return hwnd

    def _visible_point(self, window: int, x: int, y: int) -> tuple[int, int] | None:
        left, top, right, bottom = self.rect(window)
        grid = [(left + (right - left) * i // 8, top + (bottom - top) * j // 8) for j in range(7, 1, -1) for i in range(1, 8)]
        for px, py in [(x, y), *grid]:
            if self._root(int(self._user32.WindowFromPoint(wintypes.POINT(px, py)) or 0)) == window:
                return px, py
        return None

    def _only_child(self, window: int, word: str) -> int:
        found: list[int] = []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def collect(hwnd, _lparam):
            if self._user32.IsWindowVisible(hwnd) and self._user32.IsWindowEnabled(hwnd) and word in self._class(hwnd).lower():
                found.append(int(hwnd))
            return True

        self._user32.EnumChildWindows(wintypes.HWND(window), proto(collect), 0)
        return found[0] if len(found) == 1 else 0

    def hears(self, x: int, y: int) -> bool:
        try:
            self._aim(x, y)
        except InputRefused:
            return False
        return True

    def _tap(self, hwnd: int, vk: int, alt: bool = False) -> None:
        self._key(hwnd, vk, False, alt)
        self._key(hwnd, vk, True, alt)

    def _key(self, hwnd: int, vk: int, up: bool, alt: bool) -> None:
        scan = self._user32.MapVirtualKeyW(vk, 0)
        message = (0x0105 if up else 0x0104) if alt else (0x0101 if up else 0x0100)
        self._post(hwnd, message, vk, key_lparam(vk, scan, up, alt))

    def keys(self, codes: list[int]) -> None:
        if is_system_combo(codes):
            self._shared.keys(codes)
            return
        with self._lock:
            hwnd = self._keyboard()
            held = [c for c in codes if c in _MODIFIERS]
            alt = _ALT in held and _CTRL not in held
            with self._attached(hwnd):
                if self.foreground() != self._root(hwnd):
                    self._user32.SetFocus(hwnd)
                state = (ctypes.c_ubyte * 256)()
                self._user32.GetKeyboardState(state)
                pressed = (ctypes.c_ubyte * 256)(*state)
                for code in _MODIFIERS | {0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}:
                    pressed[code] = 0
                for code in held:
                    pressed[code] = pressed[_LEFT_KEYS[code]] = 0x80
                self._user32.SetKeyboardState(pressed)
                try:
                    for code in codes:
                        self._key(hwnd, code, False, alt)
                    for code in reversed(codes):
                        self._key(hwnd, code, True, alt and code != _ALT)
                    self._drain(hwnd)
                finally:
                    self._user32.SetKeyboardState(state)

    def _drain(self, hwnd: int) -> None:
        end = time.monotonic() + 0.25
        while time.monotonic() < end:
            self._send(hwnd, 0)
            time.sleep(0.03)

    def type_text(self, text: str) -> None:
        with self._lock:
            hwnd = self._keyboard()
            if self._class(hwnd).startswith("Qt") and any(ord(ch) > 0xFFFF for ch in text):
                raise InputRefused(t("Bu uygulamaya kendi klavyemle emoji yazamıyorum."))
            with self._attached(hwnd):
                if self.foreground() != self._root(hwnd):
                    self._user32.SetFocus(hwnd)
            for ch in text.replace("\r\n", "\n"):
                if self._stop():
                    return
                if ch in "\n\t":
                    self._tap(hwnd, 0x0D if ch == "\n" else 0x09)
                    continue
                raw = ch.encode("utf-16-le")
                for i in range(0, len(raw), 2):
                    self._post(hwnd, 0x0102, int.from_bytes(raw[i:i + 2], "little"), 1)

    paste_text = type_text

    def _print(self, hwnd: int):
        from PIL import Image

        left, top, right, bottom = self.rect(hwnd)
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            raise InputRefused(t("Ekran görüntüsü alınamadı."))
        screen = self._user32.GetWindowDC(hwnd)
        memory = self._gdi32.CreateCompatibleDC(screen)
        bitmap = self._gdi32.CreateCompatibleBitmap(screen, width, height)
        previous = self._gdi32.SelectObject(memory, bitmap)
        try:
            painted = self._user32.PrintWindow(hwnd, memory, 2)
            self._gdi32.SelectObject(memory, previous)
            info = _BitmapInfo(ctypes.sizeof(_BitmapInfo), width, -height, 1, 32, 0)
            data = ctypes.create_string_buffer(width * height * 4)
            rows = self._gdi32.GetDIBits(memory, bitmap, 0, height, data, ctypes.byref(info), 0)
        finally:
            self._gdi32.DeleteObject(bitmap)
            self._gdi32.DeleteDC(memory)
            self._user32.ReleaseDC(hwnd, screen)
        if not painted or rows != height:
            raise InputRefused(t("Ekran görüntüsü alınamadı."))
        return Image.frombuffer("RGB", (width, height), data, "raw", "BGRX", 0, 1)

    def capture(self):
        target = self._live().handle
        left, top, _, _ = self.rect(target)
        image = self._print(target).copy()
        for hwnd in reversed([h for h in self.surfaces() if h != target]):
            box = self.rect(hwnd)
            if box[2] > box[0] and box[3] > box[1]:
                image.paste(self._print(hwnd), (box[0] - left, box[1] - top))
        return image, target

    def region(self, box: tuple[int, int, int, int]):
        image, hwnd = self.capture()
        left, top, _, _ = self.rect(hwnd)
        return image.crop((box[0] - left, box[1] - top, box[2] - left, box[3] - top))

    def window_map(self, hwnd: int, scale: float) -> WindowMap:
        left, top, right, bottom = self.rect(hwnd)
        return WindowMap(scale, left, top, hwnd, (right - left, bottom - top), self.rect)


def default_own_input(enabled: Callable[[], bool], stop: Callable[[], bool], shared: Win32Input) -> OwnInput | None:
    return OwnInput(enabled, stop, shared) if sys.platform == "win32" else None
