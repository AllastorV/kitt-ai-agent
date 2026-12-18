from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from typing import Callable

from kitt.core.gcal import CalEvent
from kitt.core.i18n import t

_TIME_RE = re.compile(r"^\s*([01]?\d|2[0-3])[:.]([0-5]\d)\s*$")


def parse_hhmm(text: str) -> tuple[int, int] | None:
    match = _TIME_RE.match(text or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


class MeetingWatch:
    def __init__(self, lead_minutes: int = 10) -> None:
        self.lead = lead_minutes
        self._told: dict[tuple[str, str], datetime] = {}

    def due(self, events: list[CalEvent], now: datetime) -> list[str]:
        if self.lead <= 0:
            return []
        out = []
        horizon = now + timedelta(minutes=self.lead)
        for ev in events:
            if ev.all_day:
                continue
            start = ev.start if ev.start.tzinfo else ev.start.replace(tzinfo=now.tzinfo)
            key = (ev.id, start.isoformat())
            if key in self._told or not (now <= start <= horizon):
                continue
            self._told[key] = start
            minutes = max(1, round((start - now).total_seconds() / 60))
            line = t("{minutes} dakika sonra: {title}.", minutes=minutes, title=ev.title)
            if ev.location:
                line = line[:-1] + t(", yer: {place}.", place=ev.location)
            out.append(line)
        cutoff = now - timedelta(hours=1)
        for key in [k for k, start in self._told.items() if start < cutoff]:
            del self._told[key]
        return out


class UpcomingEvents:
    def __init__(self, refresh_s: float = 300.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._refresh_s = refresh_s
        self._clock = clock
        self.events: list[CalEvent] = []
        self._until: datetime | None = None
        self._at: float | None = None

    def stale(self, horizon: datetime) -> bool:
        if self._at is None or self._until is None:
            return True
        return self._clock() - self._at >= self._refresh_s or horizon > self._until

    def store(self, events: list[CalEvent], until: datetime) -> None:
        self.events = list(events)
        self._until = until
        self._at = self._clock()

    def invalidate(self) -> None:
        self._at = None


class BriefClock:
    def __init__(self, at: str, claim: Callable[[], bool], window: timedelta = timedelta(hours=2)) -> None:
        self.at = at
        self._claim = claim
        self._window = window

    def due(self, now: datetime) -> bool:
        hhmm = parse_hhmm(self.at)
        if hhmm is None:
            return False
        start = now.replace(hour=hhmm[0], minute=hhmm[1], second=0, microsecond=0)
        if not start <= now < start + self._window:
            return False
        return self._claim()
