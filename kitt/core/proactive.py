from __future__ import annotations

import re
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
        self._told: set[tuple[str, str]] = set()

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
            self._told.add(key)
            minutes = max(1, round((start - now).total_seconds() / 60))
            line = t("{minutes} dakika sonra: {title}.", minutes=minutes, title=ev.title)
            if ev.location:
                line = line[:-1] + t(", yer: {place}.", place=ev.location)
            out.append(line)
        if len(self._told) > 500:
            self._told = set(list(self._told)[-200:])
        return out


class BriefClock:
    def __init__(self, at: str, claim: Callable[[], bool]) -> None:
        self.at = at
        self._claim = claim

    def due(self, now: datetime) -> bool:
        hhmm = parse_hhmm(self.at)
        if hhmm is None:
            return False
        if (now.hour, now.minute) < hhmm:
            return False
        return self._claim()
