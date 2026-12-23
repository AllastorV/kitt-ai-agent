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
        self._holds = 0
        self._shown = False
        self.cancelled = False
        self._listeners: list[Listener] = []
        self._step_listeners: list[Callable[[str], None]] = []
        self.step = ""
        self.activity = ""
        self._activity_listeners: list[Callable[[], None]] = []
        self._cancel_listeners: list[Callable[[], None]] = []

    @property
    def active(self) -> bool:
        return self._shown

    @property
    def busy(self) -> bool:
        return self._shown or self._holds > 0

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def on_step(self, listener: Callable[[str], None]) -> None:
        self._step_listeners.append(listener)

    def set_step(self, text: str) -> None:
        text = text or ""
        if text == self.step:
            return
        self.step = text
        for listener in self._step_listeners:
            listener(text)

    def on_activity(self, listener: Callable[[], None]) -> None:
        self._activity_listeners.append(listener)

    def _set_activity(self, action: str) -> None:
        self.activity = action
        for listener in self._activity_listeners:
            listener()

    @contextmanager
    def doing(self, action: str) -> Iterator[None]:
        before = self.activity
        self._set_activity(action)
        try:
            yield
        finally:
            self._set_activity(before)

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
            first = not self._shown
            self._shown = True
        if first:
            self._notify(True)
        try:
            yield
        finally:
            with self._lock:
                self._depth -= 1
            self._settle()

    @contextmanager
    def holding(self) -> Iterator[None]:
        with self._lock:
            self._holds += 1
        try:
            yield
        finally:
            with self._lock:
                self._holds -= 1
            self._settle()

    def _settle(self) -> None:
        with self._lock:
            ended = self._shown and self._depth == 0 and self._holds == 0
            if ended:
                self._shown = False
        if ended:
            self._notify(False)
            self.set_step("")

    def _notify(self, active: bool) -> None:
        persona = "karr" if self._persona() == "karr" else "kitt"
        for listener in self._listeners:
            listener(active, persona)
