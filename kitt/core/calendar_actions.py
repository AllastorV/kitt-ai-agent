from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from kitt.core.gcal import (
    CalEvent,
    CalendarError,
    GoogleCalendar,
    NotConnected,
    _key,
    context_lines,
    find_event,
    month_name,
    parse_add,
    parse_event,
    parse_update,
    payload,
    view_range,
    weekday_name,
)
from kitt.core.i18n import t
from kitt.core.naming import fill

_LOG = logging.getLogger("kitt.calendar")
CALENDAR_ACTIONS = frozenset({"calendar_show", "calendar_add", "calendar_update", "calendar_delete", "calendar_connect"})
CONFIRM_SECONDS = 600.0
_YES = frozenset({"evet", "onayla", "onayliyorum", "onay", "yes", "confirm"})
_NO = frozenset({"hayir", "iptal", "vazgec", "dur", "istemiyorum", "no", "cancel", "stop", "dont"})


def confirm_word(text: str) -> str:
    words = [w for w in re.split(r"[\s,.!?;:]+", _key(text).replace("_", " ")) if w]
    if not words or len(words) > 3:
        return ""
    if words[0] in _NO or "_".join(words) in _NO:
        return "no"
    if words[0] in _YES or "_".join(words) in _YES:
        return "yes"
    return ""


_CAL_STEMS = (
    "takvim", "ajanda", "toplanti", "randevu", "etkinlik", "gorusme", "gorusuyor", "bulusma", "bulusuyor", "davet",
    "calendar", "agenda", "meeting", "appointment", "schedule", "event",
)
_CAL_PHRASES = (
    "bos muyum", "bos mu", "musait miyim", "musait mi", "bos vakt", "bos zaman", "yogun muyum", "ne isim var",
    "neler var", "ne var", "programim", "programimda", "programimi", "planim", "planimda", "plan var",
    "am i free", "am i busy", "free time", "what do i have", "what's on", "whats on", "my plans", "my day",
)
_DAY_WORDS = {
    "bugun": "bugun", "today": "bugun", "aksam": "bugun", "oglen": "bugun", "ogleden": "bugun", "tonight": "bugun",
    "afternoon": "bugun", "yarin": "yarin", "yarinki": "yarin", "tomorrow": "yarin",
    "hafta": "hafta", "haftaya": "hafta", "week": "hafta",
}
_WEEKDAYS = {
    "pazartesi": 0, "sali": 1, "carsamba": 2, "persembe": 3, "cuma": 4, "cumartesi": 5, "pazar": 6,
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
}


def calendar_intent(text: str, now: datetime) -> str:
    plain = _key(text).replace("_", " ").replace("'", "")
    words = re.findall(r"[a-z0-9]+", plain)
    if not words:
        return ""
    day = ""
    for word in words:
        for stem, value in _WEEKDAYS.items():
            if word.startswith(stem) and (stem != "pazar" or not word.startswith("pazartesi")):
                if stem == "cuma" and word.startswith("cumartesi"):
                    continue
                target = (value - now.weekday()) % 7
                day = (now + timedelta(days=target)).date().isoformat()
                break
        if day:
            break
        for stem, value in _DAY_WORDS.items():
            if word.startswith(stem):
                day = value
                break
        if day:
            break
    joined = " " + " ".join(words) + " "
    asks_cal = any(w.startswith(stem) for w in words for stem in _CAL_STEMS)
    asks_free = any(f" {phrase}" in joined for phrase in _CAL_PHRASES)
    if asks_cal or (asks_free and (day or "bos" in joined or "musait" in joined or "free" in joined or "busy" in joined)):
        return day or "hafta"
    return ""


@dataclass
class PendingWrite:
    kind: str
    title: str
    when: str
    body: dict = field(default_factory=dict)
    event_id: str = ""
    expires: float = 0.0


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def day_words(d: datetime) -> str:
    return f"{d.day} {month_name(d.date())} {weekday_name(d.date())}"


def spoken_when(ev: CalEvent) -> str:
    return day_words(ev.start) if ev.all_day else f"{day_words(ev.start)} {ev.start:%H:%M}"


def summary(mode: str, first: datetime, events: list[CalEvent], now: datetime) -> str:
    when = {"today": t("bugün"), "tomorrow": t("yarın"), "week": t("bu hafta")}.get(mode) or day_words(first)
    if not events:
        return _cap(t("{when} takviminde etkinlik yok.", when=when))
    upcoming = [e for e in events if e.end > now] or events
    lead = upcoming[0]
    if lead.all_day:
        at = t("tüm gün")
    elif mode == "week":
        at = f"{weekday_name(lead.start.date())} {lead.start:%H:%M}"
    else:
        at = f"{lead.start:%H:%M}"
    if len(events) == 1:
        return _cap(t("{when} bir etkinlik var: {time}, {title}.", when=when, time=at, title=lead.title))
    return _cap(t("{when} {n} etkinlik var. Sıradaki {time}: {title}.", when=when, n=len(events), time=at, title=lead.title))


def _body_of(ev: CalEvent) -> dict:
    if ev.all_day:
        return {"summary": ev.title, "start": {"date": ev.start.date().isoformat()}, "end": {"date": ev.end.date().isoformat()}}
    return {"summary": ev.title, "start": {"dateTime": ev.start.isoformat()}, "end": {"dateTime": ev.end.isoformat()}}


def _preview(body: dict) -> CalEvent:
    return parse_event({"id": "", **body})


class CalendarActions:
    def __init__(
        self,
        calendar: GoogleCalendar,
        show: Callable[[str], None],
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        clock: Callable[[], float] = time.monotonic,
        cache_seconds: float = 300.0,
    ) -> None:
        self.calendar = calendar
        self._show = show
        self._now = now
        self._clock = clock
        self._cache_seconds = cache_seconds
        self._cache: tuple[float, str] | None = None
        self._refreshing: asyncio.Future | None = None
        self.listeners: list[Callable[[], None]] = []
        self._last_view = "today"
        self._pending: PendingWrite | None = None
        self.serial = 0

    def update(self, calendar: GoogleCalendar) -> None:
        self.calendar = calendar
        self.invalidate()

    def invalidate(self) -> None:
        self._cache = None
        for listener in self.listeners:
            listener()

    async def _show_range(self, arg: str, pending: str = "") -> str:
        now = self._now()
        mode, first, end = view_range(arg, now)
        events = await asyncio.to_thread(self.calendar.list_events, first, end)
        self._show(payload(mode, first, events, pending=pending))
        self._last_view = arg if mode != "day" else first.date().isoformat()
        return summary(mode, first, events, now)

    def panel_hints(self, text: str) -> list[tuple[str, str]]:
        if not self.calendar.connected:
            return []
        arg = calendar_intent(text, self._now())
        return [("calendar_show", arg)] if arg else []

    async def _resolve(self, ref: str) -> CalEvent:
        now = self._now()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        events = await asyncio.to_thread(self.calendar.list_events, start, start + timedelta(days=61), 250)
        return find_event(events, ref)

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        arg = (arg or "").strip()
        try:
            if action == "calendar_connect":
                await asyncio.to_thread(self.calendar.authorize)
                self.invalidate()
                return True, t("Google Takvim bağlandı.")
            if not self.calendar.connected:
                raise NotConnected("token")
            if action == "calendar_show":
                return True, await self._show_range(arg)
            if action == "calendar_add":
                body = parse_add(arg, self._now())
                preview = _preview(body)
                self._hold(PendingWrite("add", preview.title, spoken_when(preview), body))
                await self._show_range(preview.start.date().isoformat())
                return True, t("{title} takvime eklensin mi: {when}? Onaylamak için evet, vazgeçmek için iptal yaz.",
                               title=preview.title, when=spoken_when(preview))
            if action == "calendar_update":
                current = await self._resolve(arg.split("|")[0])
                patch = parse_update(arg, current, self._now())
                after = _preview({**_body_of(current), **patch})
                self._hold(PendingWrite("update", after.title, spoken_when(after), patch, current.id))
                await self._show_range(current.start.date().isoformat())
                return True, t("{title} şöyle güncellensin mi: {when}? Onaylamak için evet, vazgeçmek için iptal yaz.",
                               title=after.title, when=spoken_when(after))
            if action == "calendar_delete":
                target = await self._resolve(arg)
                self._hold(PendingWrite("delete", target.title, spoken_when(target), event_id=target.id))
                await self._show_range(target.start.date().isoformat(), pending=target.id)
                return True, t("{title} silinsin mi? Paneldeki SİL düğmesine bas ya da evet yaz.", title=target.title)
        except NotConnected:
            self._show(payload("today", self._now(), [], connected=False))
            if not self.calendar.configured:
                return False, fill(t("Google Takvim kurulu değil, @ad. Ayarlar'da Bağlantılar sekmesinden istemci dosyasını seç."))
            return False, fill(t("Google Takvim bağlı değil, @ad. Ayarlar'da Bağlantılar sekmesinden bağlayabilirsin."))
        except ValueError:
            return False, fill(t("Takvim bilgisini anlayamadım, @ad."))
        except CalendarError as exc:
            reason = str(exc)
            if reason == "ambiguous":
                return False, t("Birden fazla etkinlik eşleşti; hangisi olduğunu söyle.")
            if reason == "missing":
                return False, t("Bu adla bir etkinlik bulamadım.")
            if reason == "timeout":
                return False, t("Google onayı zaman aşımına uğradı.")
            _LOG.warning("calendar_error action=%s err=%s", action, reason)
            return False, t("Google Takvim hatası: {err}", err=reason)
        except OSError as exc:
            _LOG.warning("calendar_offline action=%s err=%s", action, exc)
            return False, fill(t("Google Takvim'e ulaşamadım, @ad."))
        return False, fill(t("Komut çalışmadı, @ad."))

    def _hold(self, pending: PendingWrite) -> None:
        pending.expires = self._clock() + CONFIRM_SECONDS
        self._pending = pending
        self.serial += 1

    def has_pending(self) -> bool:
        if self._pending is not None and self._clock() > self._pending.expires:
            self._pending = None
        return self._pending is not None

    async def resolve_confirmation(self, text: str) -> str | None:
        if not self.has_pending():
            return None
        answer = confirm_word(text)
        pending = self._pending
        self._pending = None
        if answer == "no":
            return t("Tamam, takvimde değişiklik yapmadım.")
        if answer != "yes":
            return None
        try:
            if pending.kind == "add":
                created = await asyncio.to_thread(self.calendar.create_event, pending.body)
                self.invalidate()
                await self._show_range(created.start.date().isoformat())
                return t("{title} takvime eklendi: {when}.", title=created.title, when=spoken_when(created))
            if pending.kind == "update":
                changed = await asyncio.to_thread(self.calendar.update_event, pending.event_id, pending.body)
                self.invalidate()
                await self._show_range(changed.start.date().isoformat())
                return t("{title} güncellendi: {when}.", title=changed.title, when=spoken_when(changed))
        except (CalendarError, OSError) as exc:
            _LOG.warning("calendar_write_failed kind=%s err=%s", pending.kind, exc)
            return t("Google Takvim hatası: {err}", err=str(exc) or "?")
        return (await self.confirm_delete(pending.event_id))[1]

    async def confirm_delete(self, event_id: str) -> tuple[bool, str]:
        if self._pending is not None and self._pending.event_id == event_id:
            self._pending = None
        try:
            await asyncio.to_thread(self.calendar.delete_event, event_id)
            self.invalidate()
            await self._show_range(self._last_view)
            return True, t("Etkinlik silindi.")
        except (CalendarError, OSError) as exc:
            _LOG.warning("calendar_delete_failed err=%s", exc)
            return False, t("Etkinlik silinemedi.")

    async def context_block(self) -> str:
        if not self.calendar.connected:
            return ""
        if self._cache is not None and self._clock() - self._cache[0] < self._cache_seconds:
            return self._cache[1]
        task = self._refreshing
        if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
            task = self._refreshing = asyncio.ensure_future(self._refresh())
        if self._cache is not None:
            return self._cache[1]
        return await asyncio.shield(task)

    async def _refresh(self) -> str:
        now_mono = self._clock()
        now = self._now()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            events = await asyncio.to_thread(self.calendar.list_events, start, start + timedelta(days=7), 25)
        except (CalendarError, OSError) as exc:
            _LOG.warning("calendar_context_failed err=%s", exc)
            return self._cache[1] if self._cache is not None else ""
        lines = context_lines(events) or [t("(önümüzdeki 7 gün boş)")]
        block = t("Google Takvim, önümüzdeki 7 gün (yerel saat; güncelle ve sil için [id] kullan):") + "\n" + "\n".join(lines)
        self._cache = (now_mono, block)
        return block
