from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Callable, Iterator

from kitt.core.windows import fold

STOP_WORDS = frozenset({"dur", "durdur", "iptal", "vazgec", "birak", "stop", "cancel", "kes"})
MAX_NOTES = 6


def is_stop(text: str) -> bool:
    words = fold(text).strip(" .!?").split()
    return 0 < len(words) <= 2 and words[0] in STOP_WORDS


class TaskInbox:
    def __init__(self, on_stop: Callable[[], object] = lambda: None) -> None:
        self._lock = threading.Lock()
        self._depth = 0
        self._notes: list[str] = []
        self._on_stop = on_stop
        self.stopped = False

    @property
    def busy(self) -> bool:
        return self._depth > 0

    @contextmanager
    def running(self) -> Iterator[None]:
        with self._lock:
            self._depth += 1
            if self._depth == 1:
                self._notes.clear()
                self.stopped = False
        try:
            yield
        finally:
            with self._lock:
                self._depth -= 1
                if self._depth == 0:
                    self._notes.clear()

    def offer(self, text: str) -> str:
        text = text.strip()
        if not self.busy or not text:
            return ""
        if is_stop(text):
            self.stopped = True
            self._on_stop()
            return "stop"
        with self._lock:
            if len(self._notes) >= MAX_NOTES:
                return "full"
            self._notes.append(text)
        return "added"

    def drain(self) -> list[str]:
        with self._lock:
            notes, self._notes = self._notes, []
        return notes
