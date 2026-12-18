from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from kitt.core.calendar_actions import confirm_word
from kitt.core.i18n import t

CONFIRM_SECONDS = 120.0


@dataclass
class Pending:
    summary: str
    run: Callable[[], Awaitable[tuple[bool, str]]]
    expires: float


class ConfirmGate:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._pending: Pending | None = None
        self.serial = 0

    def ask(self, summary: str, run: Callable[[], Awaitable[tuple[bool, str]]]) -> str:
        self._pending = Pending(summary, run, self._clock() + CONFIRM_SECONDS)
        self.serial += 1
        return t("Emin misin: {summary}? Onay için evet, vazgeçmek için hayır de.", summary=summary)

    def clear(self) -> None:
        self._pending = None

    def has_pending(self) -> bool:
        if self._pending is not None and self._clock() > self._pending.expires:
            self._pending = None
        return self._pending is not None

    async def resolve(self, text: str) -> str | None:
        if not self.has_pending():
            return None
        answer = confirm_word(text)
        if not answer:
            return None
        pending, self._pending = self._pending, None
        if answer == "no":
            return t("Vazgeçildi.")
        ok, detail = await pending.run()
        return detail or (t("Tamam.") if ok else t("Komut çalışmadı."))
