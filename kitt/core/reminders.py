from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

REMINDER_ACTIONS = frozenset({"reminder_add", "reminder_list", "reminder_delete"})
_REL_RE = re.compile(r"^\s*(\d+)\s*(dk|dakika|min|minute|minutes|sa|saat|h|hour|hours)\b", re.IGNORECASE)


@dataclass
class Reminder:
    id: str
    at: str
    text: str


def parse_reminder(arg: str, now: datetime) -> tuple[datetime, str]:
    when, sep, text = arg.partition("|")
    text = text.strip()
    if not sep or not text:
        raise ValueError("format")
    rel = _REL_RE.match(when)
    if rel:
        amount = int(rel.group(1))
        unit = rel.group(2).lower()
        delta = timedelta(minutes=amount) if unit in ("dk", "dakika", "min", "minute", "minutes") else timedelta(hours=amount)
        return now + delta, text
    when = when.strip()
    for fmt in ("%Y-%m-%d %H:%M", "%H:%M"):
        try:
            parsed = datetime.strptime(when, fmt)
        except ValueError:
            continue
        if fmt == "%H:%M":
            parsed = now.replace(hour=parsed.hour, minute=parsed.minute, second=0, microsecond=0)
            if parsed <= now:
                parsed += timedelta(days=1)
        return parsed, text
    raise ValueError("time")


class ReminderStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._items: list[Reminder] = []
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            self._items = [Reminder(**r) for r in raw if isinstance(r, dict)]
        except (OSError, ValueError, TypeError):
            self._items = []

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps([asdict(r) for r in self._items], ensure_ascii=False, indent=1), encoding="utf-8")

    def add(self, at: datetime, text: str) -> Reminder:
        item = Reminder(uuid.uuid4().hex[:6], at.strftime("%Y-%m-%d %H:%M"), text[:300])
        self._items.append(item)
        self._items.sort(key=lambda r: r.at)
        self._save()
        return item

    def list(self) -> list[Reminder]:
        return list(self._items)

    def delete(self, key: str) -> bool:
        key = key.strip().lower()
        if not key:
            return False
        match = next((r for r in self._items if r.id == key), None) or next(
            (r for r in self._items if key in r.text.lower()), None
        )
        if match is None:
            return False
        self._items.remove(match)
        self._save()
        return True

    def pop_due(self, now: datetime) -> list[Reminder]:
        stamp = now.strftime("%Y-%m-%d %H:%M")
        due = [r for r in self._items if r.at <= stamp]
        if due:
            self._items = [r for r in self._items if r.at > stamp]
            self._save()
        return due
