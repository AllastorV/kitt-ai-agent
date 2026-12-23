from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from kitt.core.ui_tree import Control, ranked

MAX_BADGES = 48
BADGE_SECONDS = 20.0
MIN_BADGE_GAP_PX = 26

Marks = list[tuple[int, tuple[int, int, int, int]]]


def spread(controls: list[Control], limit: int = MAX_BADGES, gap: int = MIN_BADGE_GAP_PX) -> list[Control]:
    out: list[Control] = []
    placed: list[tuple[int, int]] = []
    for control in ranked(controls, limit * 2):
        x, y = control.rect[0], control.rect[1]
        if any(abs(x - px) < gap and abs(y - py) < gap for px, py in placed):
            continue
        placed.append((x, y))
        out.append(control)
        if len(out) >= limit:
            break
    return out


@dataclass
class Board:
    window: int
    controls: list[Control]
    expires: float


class BadgeBoard:
    def __init__(self, clock: Callable[[], float] = time.monotonic, on_marks: Callable[[Marks], None] | None = None) -> None:
        self._clock = clock
        self._on_marks = on_marks or (lambda marks: None)
        self._board: Board | None = None

    @property
    def showing(self) -> bool:
        return self._board is not None and self._clock() < self._board.expires

    @property
    def window(self) -> int:
        return self._board.window if self._board is not None else 0

    def show(self, controls: list[Control], window: int) -> int:
        picked = spread(controls, MAX_BADGES)
        if not picked:
            self.hide()
            return 0
        self._board = Board(window, picked, self._clock() + BADGE_SECONDS)
        self._on_marks([(i + 1, c.rect) for i, c in enumerate(picked)])
        return len(picked)

    def hide(self) -> None:
        had = self._board is not None
        self._board = None
        if had:
            self._on_marks([])

    def highlight(self, number: int) -> None:
        if self._board is not None and 1 <= number <= len(self._board.controls):
            self._on_marks([(number, self._board.controls[number - 1].rect)])

    def peek(self, number: int, window: int) -> tuple[Control | None, str]:
        board = self._board
        if board is None or self._clock() >= board.expires:
            return None, "expired"
        if window and board.window and window != board.window:
            return None, "window"
        if not 1 <= number <= len(board.controls):
            return None, "missing"
        return board.controls[number - 1], ""

    def pick(self, number: int, window: int) -> tuple[Control | None, str]:
        control, reason = self.peek(number, window)
        if reason in ("expired", "window"):
            self.hide()
        return control, reason

    def expire(self) -> bool:
        if self._board is not None and self._clock() >= self._board.expires:
            self.hide()
            return True
        return False
