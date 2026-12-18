from __future__ import annotations

import ctypes
import ctypes.wintypes
import threading
from typing import Callable

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_MOD_MAP = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
    "meta": MOD_WIN,
}

_VK_MAP: dict[str, int] = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "backspace": 0x08,
    "insert": 0x2D,
    "delete": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pgup": 0x21,
    "pgdown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
}
for _d in "0123456789":
    _VK_MAP[_d] = ord(_d)
for _c in "abcdefghijklmnopqrstuvwxyz":
    _VK_MAP[_c] = ord(_c.upper())
for _n in range(1, 13):
    _VK_MAP[f"f{_n}"] = 0x6F + _n


def parse_hotkey(spec: str) -> tuple[int, int]:
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError(f"Gecersiz kisayol: {spec}")
    mods = 0
    key_name = parts[-1]
    for mod_name in parts[:-1]:
        flag = _MOD_MAP.get(mod_name)
        if flag is None:
            raise ValueError(f"Bilinmeyen mod tusu: {mod_name}")
        mods |= flag
    vk = _VK_MAP.get(key_name)
    if vk is None:
        raise ValueError(f"Bilinmeyen tus: {key_name}")
    return mods | MOD_NOREPEAT, vk


class HotkeyListener:
    def __init__(self, hotkey: str, on_trigger: Callable[[], None], hotkey_id: int = 1) -> None:
        self._mods, self._vk = parse_hotkey(hotkey)
        self._on_trigger = on_trigger
        self._hotkey_id = hotkey_id
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._ready = threading.Event()
        self._registered = False

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return self._registered
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return self._registered

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        self._registered = bool(user32.RegisterHotKey(None, self._hotkey_id, self._mods, self._vk))
        self._ready.set()
        if not self._registered:
            return
        msg = ctypes.wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == self._hotkey_id:
                    self._on_trigger()
        finally:
            user32.UnregisterHotKey(None, self._hotkey_id)

    def stop(self) -> None:
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread_id = 0
        self._registered = False
