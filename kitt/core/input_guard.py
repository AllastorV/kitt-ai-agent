from __future__ import annotations

import asyncio
import ctypes
import os
import threading
import time
from typing import Awaitable, Callable, Protocol

from kitt.core.i18n import t

HOLD_LIMIT_S = 5.0
POLL_S = 0.05
TYPING_ACTIONS = frozenset({"type_text", "paste_text", "key_combo"})


class GuardProbe(Protocol):
    def buttons_held(self) -> bool: ...
    def foreground(self) -> int: ...
    def typed(self) -> int: ...


class KeyCounter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._count = 0

    def bump(self) -> None:
        with self._lock:
            self._count += 1

    @property
    def count(self) -> int:
        with self._lock:
            return self._count


class Win32Probe:
    def __init__(self, counter: KeyCounter) -> None:
        self._counter = counter

    def buttons_held(self) -> bool:
        user32 = ctypes.windll.user32
        return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x01, 0x02, 0x04))

    def foreground(self) -> int:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return 0
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return 0 if pid.value == os.getpid() else int(hwnd)

    def typed(self) -> int:
        return self._counter.count


class NullProbe:
    def buttons_held(self) -> bool:
        return False

    def foreground(self) -> int:
        return 0

    def typed(self) -> int:
        return 0


class InputGuard:
    def __init__(
        self,
        probe: GuardProbe | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        hold_limit: float = HOLD_LIMIT_S,
    ) -> None:
        self.probe = probe or NullProbe()
        self._sleep = sleep
        self._clock = clock
        self._hold_limit = hold_limit
        self._typed = 0
        self._focus = 0

    def settle(self) -> None:
        try:
            self._typed = self.probe.typed()
            self._focus = self.probe.foreground()
        except Exception:
            self._typed, self._focus = 0, 0

    async def before(self, action: str) -> str:
        try:
            start = self._clock()
            while self.probe.buttons_held():
                if self._clock() - start >= self._hold_limit:
                    return t("Fare tuşu basılı kaldı, durdum.")
                await self._sleep(POLL_S)
            if self.probe.typed() != self._typed:
                return t("Klavyeyi kullandın, durdum.")
            if action in TYPING_ACTIONS and self._focus:
                now = self.probe.foreground()
                if now and now != self._focus:
                    return t("Pencere değişti, yazmadan durdum.")
        except Exception:
            return ""
        return ""
