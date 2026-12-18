from __future__ import annotations

import ctypes
import os
import subprocess
from typing import Callable
from urllib.parse import urlparse

from kitt.core.naming import fill
from kitt.core.i18n import t

_MEDIA_KEYS = {
    "media_play_pause": 0xB3,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "mute": 0xAD,
}
_KEYEVENTF_KEYUP = 0x0002


def _press_vk(vk: int) -> None:
    user32 = ctypes.windll.user32
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)


def _lock() -> None:
    ctypes.windll.user32.LockWorkStation()


def _copy(text: str) -> None:
    subprocess.run(["clip"], input=("﻿" + text).encode("utf-16-le"), check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class SystemActions:
    def __init__(
        self,
        app_shortcuts: dict[str, str],
        press_vk: Callable[[int], None] = _press_vk,
        lock: Callable[[], None] = _lock,
        open_target: Callable[[str], None] = os.startfile,
        copy: Callable[[str], None] = _copy,
    ) -> None:
        self._apps = {k.strip().lower(): v for k, v in app_shortcuts.items()}
        self._press_vk = press_vk
        self._lock = lock
        self._open = open_target
        self._copy = copy

    def update_shortcuts(self, app_shortcuts: dict[str, str]) -> None:
        self._apps = {k.strip().lower(): v for k, v in app_shortcuts.items()}

    def run(self, action: str, arg: str = "") -> tuple[bool, str]:
        if action in _MEDIA_KEYS:
            steps = 5 if action in ("volume_up", "volume_down") else 1
            for _ in range(steps):
                self._press_vk(_MEDIA_KEYS[action])
            return True, ""
        if action == "lock":
            self._lock()
            return True, ""
        if action == "open_url":
            url = arg.strip()
            if urlparse(url).scheme not in ("http", "https"):
                return False, t("Yalnız http ya da https adresi açabilirim.")
            self._open(url)
            return True, ""
        if action == "open_app":
            target = self._apps.get(arg.strip().lower())
            if target is None:
                names = ", ".join(sorted(self._apps)) or "yok"
                return False, t("Bu uygulama kısayollarımda yok. Tanıdıklarım: {names}.", names=names)
            self._open(target)
            return True, ""
        if action == "clipboard":
            if not arg:
                return False, t("Panoya kopyalanacak metin boş.")
            self._copy(arg)
            return True, ""
        return False, fill(t("Bu sistem komutunu tanımıyorum, @ad."))
