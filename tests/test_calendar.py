from __future__ import annotations

import asyncio
import json
import sys
import urllib.parse
from datetime import date, datetime, timedelta, timezone

import pytest

from kitt.brain.providers import build_brain_prompt
from kitt.core import gcal
from kitt.core.calendar_actions import CalendarActions, calendar_intent, confirm_word, summary
from kitt.core.gcal import (
    CalEvent,
    CalendarError,
    GoogleCalendar,
    context_lines,
    day_counts,
    find_event,
    next_event,
    parse_add,
    parse_duration,
    parse_update,
    parse_when,
    view_range,
)
from kitt.core.i18n import set_language

TZ = timezone(timedelta(hours=3))
NOW = datetime(2026, 12, 17, 9, 30, tzinfo=TZ)


def ev(eid, title, start, minutes=60, all_day=False, location=""):
    if all_day:
        return CalEvent(eid, title, start, start + timedelta(days=1), True, location)
    return CalEvent(eid, title, start, start + timedelta(minutes=minutes), False, location)


@pytest.fixture(autouse=True)
def _turkish():
    set_language("tr")
    yield
    set_language("tr")


def test_parse_when_formats():
    assert parse_when("2026-12-18 14:30", NOW) == (datetime(2026, 12, 18, 14, 30, tzinfo=TZ), False)
    assert parse_when("18.12.2026 14:30", NOW)[0] == datetime(2026, 12, 18, 14, 30, tzinfo=TZ)
    assert parse_when("2026-12-18", NOW) == (datetime(2026, 12, 18, tzinfo=TZ), True)
    with pytest.raises(ValueError):
        parse_when("yarın akşam", NOW)


def test_parse_duration():
    assert parse_duration("45") == 45
    assert parse_duration("1.5 saat") == 90
    assert parse_duration("2h") == 120
    assert parse_duration("tüm gün") is None
    with pytest.raises(ValueError):
        parse_duration("biraz")


def test_parse_add_timed_and_all_day():
    body = parse_add("2026-12-18 14:30 | 45 | Dişçi | Kadıköy", NOW)
    assert body["summary"] == "Dişçi"
    assert body["location"] == "Kadıköy"
    assert body["start"] == {"dateTime": "2026-12-18T14:30:00+03:00"}
    assert body["end"] == {"dateTime": "2026-12-18T15:15:00+03:00"}
    assert parse_add("2026-12-18 10:00 | | Toplantı", NOW)["end"] == {"dateTime": "2026-12-18T11:00:00+03:00"}
    day = parse_add("2026-12-20 | | Doğum günü", NOW)
    assert day["start"] == {"date": "2026-12-20"} and day["end"] == {"date": "2026-12-21"}
    with pytest.raises(ValueError):
        parse_add("2026-12-18 10:00 | 30", NOW)


def test_parse_update_keeps_duration_and_moves():
    current = ev("a1", "Tasarım", datetime(2026, 12, 18, 10, 0, tzinfo=TZ), 90)
    patch = parse_update("a1 | 2026-12-19 11:00", current, NOW)
    assert patch["start"] == {"dateTime": "2026-12-19T11:00:00+03:00"}
    assert patch["end"] == {"dateTime": "2026-12-19T12:30:00+03:00"}
    assert parse_update("a1 | | | Yeni ad", current, NOW) == {"summary": "Yeni ad"}
    with pytest.raises(ValueError):
        parse_update("a1", current, NOW)


def test_view_range_modes():
    assert view_range("", NOW)[0] == "today"
    mode, first, end = view_range("yarın", NOW)
    assert mode == "tomorrow" and first == datetime(2026, 12, 18, tzinfo=TZ) and end - first == timedelta(days=1)
    assert view_range("hafta", NOW)[2] - view_range("hafta", NOW)[1] == timedelta(days=7)
    assert view_range("2026-12-24", NOW)[:2] == ("day", datetime(2026, 12, 24, tzinfo=TZ))


def test_find_event():
    events = [ev("x1", "Dişçi randevusu", NOW), ev("x2", "Tasarım review", NOW), ev("x3", "Tasarım sync", NOW)]
    assert find_event(events, "[x2]").id == "x2"
    assert find_event(events, "dişçi").id == "x1"
    with pytest.raises(CalendarError, match="ambiguous"):
        find_event(events, "tasarım")
    with pytest.raises(CalendarError, match="missing"):
        find_event(events, "spor")


def test_next_event_and_counts():
    ongoing = ev("a", "Stand-up", NOW - timedelta(minutes=10), 30)
    later = ev("b", "Öğle", NOW + timedelta(hours=3))
    whole = ev("c", "Tatil", datetime(2026, 12, 17, tzinfo=TZ), all_day=True)
    found, seconds, live = next_event([later, whole, ongoing], NOW)
    assert found is ongoing and live and seconds == 20 * 60
    found, seconds, live = next_event([later], NOW)
    assert found is later and not live and seconds == 3 * 3600
    trip = CalEvent("d", "Gezi", datetime(2026, 12, 19, tzinfo=TZ), datetime(2026, 12, 21, tzinfo=TZ), True, "")
    assert day_counts([ongoing, later, whole, trip], date(2026, 12, 17)) == [3, 0, 1, 1, 0, 0, 0]


def test_context_lines_and_summary():
    items = [ev("b", "Öğle", NOW + timedelta(hours=3), location="Moda"), ev("a", "Stand-up", NOW)]
    lines = context_lines(items)
    assert lines[0].startswith("[a] 2026-12-17 ") and "09:30–10:30 Stand-up" in lines[0]
    assert lines[1].endswith("Öğle @ Moda")
    today = datetime(2026, 12, 17, tzinfo=TZ)
    assert summary("today", today, [], NOW) == "Bugün takviminde etkinlik yok."
    assert summary("today", today, items[::-1], NOW) == "Bugün 2 etkinlik var. Sıradaki 09:30: Stand-up."


class FakeHttp:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = list(responses or [])

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        if url == gcal.TOKEN_URL:
            fields = dict(urllib.parse.parse_qsl(body.decode()))
            data = {"access_token": f"tok-{len(self.calls)}", "expires_in": 3600}
            if fields.get("grant_type") == "authorization_code":
                data["refresh_token"] = "refresh-1"
            return 200, json.dumps(data).encode()
        return self.responses.pop(0) if self.responses else (200, b"{}")


def make_calendar(tmp_path, http, clock=lambda: 1000.0, token=None):
    client = tmp_path / "client.json"
    client.write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "sec"}}), encoding="utf-8")
    token_path = tmp_path / "token.json"
    if token is not None:
        token_path.write_text(json.dumps(token), encoding="utf-8")
    return GoogleCalendar(str(client), "primary", token_path=token_path, http=http, clock=clock)


def test_exchange_code_sends_pkce_and_stores_token(tmp_path):
    http = FakeHttp()
    cal = make_calendar(tmp_path, http)
    assert cal.configured and not cal.connected
    cal.exchange_code("code-1", "http://127.0.0.1:5000/", "verifier-1")
    fields = dict(urllib.parse.parse_qsl(http.calls[0][3].decode()))
    assert fields["code_verifier"] == "verifier-1" and fields["client_secret"] == "sec"
    assert cal.connected
    url = cal.auth_url("http://127.0.0.1:5000/", "st", "ch")
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert query["code_challenge_method"] == "S256" and query["scope"] == gcal.SCOPE and query["access_type"] == "offline"
    cal.disconnect()
    assert not cal.connected


def test_refreshes_expired_token_and_retries_401(tmp_path):
    item = {"id": "e1", "summary": "Dişçi", "start": {"dateTime": "2026-12-18T14:30:00+03:00"}, "end": {"dateTime": "2026-12-18T15:00:00+03:00"}}
    http = FakeHttp([(401, b"{}"), (200, json.dumps({"items": [item, {"id": "gone", "status": "cancelled"}]}).encode())])
    cal = make_calendar(tmp_path, http, token={"access_token": "old", "refresh_token": "r", "expires_at": 5000.0})
    events = cal.list_events(NOW, NOW + timedelta(days=1))
    assert [e.id for e in events] == ["e1"]
    assert http.calls[0][2]["Authorization"] == "Bearer old"
    assert http.calls[1][1] == gcal.TOKEN_URL
    assert http.calls[2][2]["Authorization"].startswith("Bearer tok-")
    stored = json.loads((tmp_path / "token.json").read_text())
    if sys.platform == "win32":
        assert stored["refresh_token"] != "r" and stored["refresh_token"].startswith("enc:dpapi:")
    assert cal._load_token()["refresh_token"] == "r"
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(http.calls[2][1]).query))
    assert query["singleEvents"] == "true" and query["orderBy"] == "startTime"


def test_write_calls_send_no_invites(tmp_path):
    item = {"id": "e1", "summary": "X", "start": {"date": "2026-12-20"}, "end": {"date": "2026-12-21"}}
    http = FakeHttp([(200, json.dumps(item).encode()), (200, json.dumps(item).encode()), (204, b"")])
    cal = make_calendar(tmp_path, http, token={"access_token": "a", "refresh_token": "r", "expires_at": 99999.0})
    assert cal.create_event({"summary": "X"}).all_day
    cal.update_event("e1", {"summary": "X"})
    cal.delete_event("e1")
    methods = [c[0] for c in http.calls]
    assert methods == ["POST", "PATCH", "DELETE"]
    assert all("sendUpdates=none" in c[1] for c in http.calls)
    assert http.calls[1][1].split("?")[0].endswith("/calendars/primary/events/e1")


def test_api_error_message_surfaces(tmp_path):
    http = FakeHttp([(403, json.dumps({"error": {"message": "Forbidden"}}).encode())])
    cal = make_calendar(tmp_path, http, token={"access_token": "a", "refresh_token": "r", "expires_at": 99999.0})
    with pytest.raises(CalendarError, match="Forbidden"):
        cal.list_events(NOW, NOW)


class FakeCalendar:
    def __init__(self, events=None, configured=True, connected=True):
        self.events = list(events or [])
        self.configured = configured
        self.connected = connected
        self.created = []
        self.patched = []
        self.deleted = []
        self.list_calls = 0

    def list_events(self, start, end, limit=50):
        self.list_calls += 1
        return [e for e in self.events if e.end > start and e.start < end]

    def create_event(self, body):
        start = datetime.fromisoformat(body["start"]["dateTime"])
        new = CalEvent("n1", body["summary"], start, datetime.fromisoformat(body["end"]["dateTime"]), False, "")
        self.created.append(body)
        self.events.append(new)
        return new

    def update_event(self, event_id, patch):
        self.patched.append((event_id, patch))
        old = next(e for e in self.events if e.id == event_id)
        return CalEvent(event_id, patch.get("summary", old.title), old.start, old.end, old.all_day, old.location)

    def delete_event(self, event_id):
        self.deleted.append(event_id)
        self.events = [e for e in self.events if e.id != event_id]


def actions(fake, shown, clock=lambda: 0.0):
    return CalendarActions(fake, shown.append, now=lambda: NOW, clock=clock)


def test_confirm_word():
    assert confirm_word("Evet") == "yes"
    assert confirm_word("tamam ekle") == ""
    assert confirm_word("ok") == ""
    assert confirm_word("evet ekle") == "yes"
    assert confirm_word("yes please") == "yes"
    assert confirm_word("İptal") == "no"
    assert confirm_word("vazgeç") == "no"
    assert confirm_word("evet ama saati beşe al lütfen") == ""
    assert confirm_word("bu hafta ne var") == ""


def test_add_waits_for_written_yes():
    shown = []
    fake = FakeCalendar()
    act = actions(fake, shown)
    ok, msg = asyncio.run(act.run("calendar_add", "2026-12-18 14:30 | 30 | Dişçi"))
    assert ok and "eklensin mi" in msg and fake.created == []
    assert act.has_pending()
    assert json.loads(shown[-1])["first"] == "2026-12-18"
    reply = asyncio.run(act.resolve_confirmation("evet"))
    assert reply.startswith("Dişçi takvime eklendi: 18 Aralık")
    assert fake.created[0]["summary"] == "Dişçi" and not act.has_pending()
    assert asyncio.run(act.resolve_confirmation("evet")) is None
    ok, msg = asyncio.run(act.run("calendar_add", "sonra | | x"))
    assert not ok and "anlayamadım" in msg


def test_cancel_and_other_text_drop_pending():
    fake = FakeCalendar()
    act = actions(fake, [])
    asyncio.run(act.run("calendar_add", "2026-12-18 14:30 | 30 | Dişçi"))
    assert "değişiklik yapmadım" in asyncio.run(act.resolve_confirmation("iptal"))
    asyncio.run(act.run("calendar_add", "2026-12-18 14:30 | 30 | Dişçi"))
    assert asyncio.run(act.resolve_confirmation("yarın hava nasıl")) is None
    assert not act.has_pending() and fake.created == []


def test_pending_expires():
    now = [0.0]
    fake = FakeCalendar()
    act = actions(fake, [], clock=lambda: now[0])
    asyncio.run(act.run("calendar_add", "2026-12-18 14:30 | 30 | Dişçi"))
    now[0] = 601.0
    assert asyncio.run(act.resolve_confirmation("evet")) is None
    assert fake.created == []


def test_delete_by_panel_or_yes():
    shown = []
    fake = FakeCalendar([ev("d1", "Dişçi", NOW + timedelta(days=1)), ev("d2", "Spor", NOW + timedelta(days=2))])
    act = actions(fake, shown)
    ok, msg = asyncio.run(act.run("calendar_delete", "dişçi"))
    assert ok and "SİL" in msg and fake.deleted == []
    assert json.loads(shown[-1])["pending"] == "d1"
    ok, msg = asyncio.run(act.confirm_delete("d1"))
    assert ok and fake.deleted == ["d1"] and not act.has_pending()
    asyncio.run(act.run("calendar_delete", "spor"))
    assert asyncio.run(act.resolve_confirmation("evet")) == "Etkinlik silindi."
    assert fake.deleted == ["d1", "d2"]


def test_update_waits_and_ambiguous():
    shown = []
    fake = FakeCalendar([ev("u1", "Tasarım review", NOW + timedelta(hours=2)), ev("u2", "Tasarım sync", NOW + timedelta(hours=4))])
    act = actions(fake, shown)
    ok, msg = asyncio.run(act.run("calendar_update", "u1 | | | Tasarım kritik"))
    assert ok and "güncellensin mi" in msg and fake.patched == []
    asyncio.run(act.resolve_confirmation("onayla"))
    assert fake.patched == [("u1", {"summary": "Tasarım kritik"})]
    ok, msg = asyncio.run(act.run("calendar_update", "tasarım | 2026-12-18 10:00"))
    assert not ok and "Birden fazla" in msg


def test_actions_not_connected_shows_offline_panel():
    shown = []
    ok, msg = asyncio.run(actions(FakeCalendar(connected=False), shown).run("calendar_show", "bugün"))
    assert not ok and "bağlı değil" in msg
    assert json.loads(shown[-1])["connected"] is False
    ok, msg = asyncio.run(actions(FakeCalendar(configured=False, connected=False), shown).run("calendar_show", ""))
    assert "kurulu değil" in msg


def test_context_block_is_cached():
    fake = FakeCalendar([ev("c1", "Stand-up", NOW + timedelta(hours=1))])
    act = actions(fake, [])
    first = asyncio.run(act.context_block())
    assert "[c1]" in first and "Stand-up" in first
    assert asyncio.run(act.context_block()) == first
    assert fake.list_calls == 1
    assert asyncio.run(actions(FakeCalendar(connected=False), []).context_block()) == ""


def test_brain_prompt_has_clock_and_calendar_rules():
    prompt = build_brain_prompt("takvimimde ne var", "", "", ["claude"], now=NOW)
    assert "Şu an: 2026-12-17 Perşembe 09:30" in prompt
    assert "calendar_add" in prompt and "calendar_show" in prompt
    set_language("en")
    prompt = build_brain_prompt("what's on my calendar", "", "", ["claude"], now=NOW)
    assert "Now: 2026-12-17 Thursday 09:30" in prompt
    assert "calendar_delete" in prompt


def test_calendar_intent_without_saying_calendar():
    now = datetime(2026, 12, 17, 10, 0)
    assert calendar_intent("Yarın boş muyum?", now) == "yarin"
    assert calendar_intent("cuma ne var", now) == "2026-12-18"
    assert calendar_intent("Cumartesi planım var mı", now) == "2026-12-19"
    assert calendar_intent("pazar günü programım ne", now) == "2026-12-20"
    assert calendar_intent("Öğleden sonra müsait miyim", now) == "bugun"
    assert calendar_intent("bu hafta yoğun muyum", now) == "hafta"
    assert calendar_intent("Ali'yle ne zaman görüşüyorum", now) == "hafta"
    assert calendar_intent("am I free tomorrow", now) == "yarin"
    assert calendar_intent("what's on friday", now) == "2026-12-18"


def test_calendar_intent_ignores_other_talk():
    now = datetime(2026, 12, 17, 10, 0)
    for text in ("Hava nasıl yarın", "bugün çok yoruldum", "şarkıyı aç", "ne var ne yok", "Programı kapat", ""):
        assert calendar_intent(text, now) == ""


def test_panel_hints_only_when_connected():
    shown = []
    assert actions(FakeCalendar(), shown).panel_hints("yarın boş muyum") == [("calendar_show", "yarin")]
    assert actions(FakeCalendar(), shown).panel_hints("selam") == []
    assert actions(FakeCalendar(connected=False), shown).panel_hints("yarın boş muyum") == []
