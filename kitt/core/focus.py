from __future__ import annotations

import time

from kitt.core.naming import fill
from kitt.core.i18n import t


class FocusMode:
    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._started = 0.0
        self._until = 0.0
        self._held: list[str] = []

    @property
    def active(self) -> bool:
        return self._until > 0.0

    def remaining(self) -> float:
        return max(0.0, self._until - self._clock()) if self.active else 0.0

    def start(self, minutes: float) -> float:
        minutes = max(1.0, min(240.0, float(minutes)))
        self._started = self._clock()
        self._until = self._started + minutes * 60.0
        self._held = []
        return minutes

    def hold(self, message: str) -> None:
        self._held.append(message)

    def stop(self) -> tuple[str, list[str]]:
        if not self.active:
            return t("Takip modu zaten kapalı."), []
        minutes = max(1, round((self._clock() - self._started) / 60.0))
        held, self._held = self._held, []
        self._until = 0.0
        if not held:
            return fill(t("Takip bitti, @ad. {minutes} dakika sürdü, bu sürede gelen bir şey olmadı.", minutes=minutes)), held
        return (
            fill(t("Takip bitti, @ad. {minutes} dakika sürdü. Bu sürede {n} bildirim biriktirdim, Telegram'a döküm bıraktım.", minutes=minutes, n=len(held))),
            held,
        )
