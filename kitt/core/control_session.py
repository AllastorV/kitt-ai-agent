from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Callable, Iterator

Listener = Callable[[bool, str], None]


class ControlSession:
    def __init__(self, persona: Callable[[], str] = lambda: "kitt") -> None:
        self._persona = persona
        self._lock = threading.Lock()
        self._depth = 0
        self.cancelled = False
        self._listeners: list[Listener] = []
        self._cancel_listeners: list[Callable[[], None]] = []

    @property
    def active(self) -> bool:
        return self._depth > 0

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def on_cancel(self, listener: Callable[[], None]) -> None:
        self._cancel_listeners.append(listener)

    def reset(self) -> None:
        self.cancelled = False

    def cancel(self) -> bool:
        with self._lock:
            if not self.active or self.cancelled:
                return False
            self.cancelled = True
        for listener in self._cancel_listeners:
            listener()
        return True

    @contextmanager
    def running(self) -> Iterator[None]:
        with self._lock:
            self._depth += 1
            first = self._depth == 1
        if first:
            self._notify(True)
        try:
            yield
        finally:
            with self._lock:
                self._depth -= 1
                last = self._depth == 0
            if last:
                self._notify(False)

    def _notify(self, active: bool) -> None:
        persona = "karr" if self._persona() == "karr" else "kitt"
        for listener in self._listeners:
            listener(active, persona)
