from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from kitt.core.calendar_actions import confirm_word
from kitt.core.i18n import t

CONFIRM_SECONDS = 120.0
INPUT_CONFIRM_SECONDS = 30.0


@dataclass
class Pending:
    summary: str
    run: Callable[[], Awaitable[tuple[bool, str]]]
    expires: float
    strong: bool = False


class ConfirmGate:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._pending: Pending | None = None
        self.serial = 0
        self.listeners: list[Callable[[], None]] = []

    def ask(
        self,
        summary: str,
        run: Callable[[], Awaitable[tuple[bool, str]]],
        ttl: float | None = None,
        strong: bool = False,
    ) -> str:
        self._pending = Pending(summary, run, self._clock() + (ttl or CONFIRM_SECONDS), strong)
        self.serial += 1
        self._notify()
        if strong:
            return t(
                "Emin misin: {summary}? Bu adımı sesle onaylayamam; Telegram'dan evet yaz ya da Ctrl+Enter'a bas.",
                summary=summary,
            )
        return t("Emin misin: {summary}? Onay için evet, vazgeçmek için hayır de.", summary=summary)

    def clear(self) -> None:
        had = self._pending is not None
        self._pending = None
        if had:
            self._notify()

    def has_pending(self) -> bool:
        if self._pending is not None and self._clock() > self._pending.expires:
            self._pending = None
            self._notify()
        return self._pending is not None

    def remaining(self) -> float:
        return max(0.0, self._pending.expires - self._clock()) if self._pending is not None else 0.0

    def needs_key(self) -> bool:
        return self.has_pending() and self._pending.strong

    async def resolve(self, text: str, spoken: bool = False) -> str | None:
        if not self.has_pending():
            return None
        answer = confirm_word(text)
        if not answer:
            return None
        if answer == "yes" and spoken and self._pending.strong:
            return t("Bu adım için sesli evet yetmez; Telegram'dan evet yaz ya da Ctrl+Enter'a bas.")
        return await self._finish(answer)

    async def resolve_key(self) -> str | None:
        if not self.needs_key():
            return None
        return await self._finish("yes")

    async def _finish(self, answer: str) -> str:
        pending, self._pending = self._pending, None
        self._notify()
        if answer == "no":
            return t("Vazgeçildi.")
        ok, detail = await pending.run()
        return detail or (t("Tamam.") if ok else t("Komut çalışmadı."))

    def _notify(self) -> None:
        for listener in list(self.listeners):
            try:
                listener()
            except Exception:
                pass
