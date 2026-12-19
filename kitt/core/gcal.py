from __future__ import annotations

import base64
import hashlib
import http.server
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from kitt.config import default_config_path
from kitt.core.i18n import language
from kitt.core.secret_store import protect_fields, unprotect, unprotect_fields

_TOKEN_SECRET_FIELDS = ("access_token", "refresh_token")
_CLIENT_SECRET_FIELDS = ("client_id", "client_secret")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API_URL = "https://www.googleapis.com/calendar/v3"
SCOPE = "https://www.googleapis.com/auth/calendar.events"

HttpFn = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]

WEEKDAYS = {
    "tr": ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}
WEEKDAYS_SHORT = {
    "tr": ("PZT", "SAL", "ÇAR", "PER", "CUM", "CMT", "PAZ"),
    "en": ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"),
}
MONTHS = {
    "tr": ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"),
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
}
_ALL_DAY_WORDS = ("all", "allday", "all_day", "tum_gun", "tumgun", "gun", "day")
_TODAY_WORDS = ("", "today", "bugun")
_TOMORROW_WORDS = ("tomorrow", "yarin")
_WEEK_WORDS = ("week", "hafta", "bu_hafta", "this_week", "7")


class CalendarError(Exception):
    pass


class NotConnected(CalendarError):
    pass


@dataclass(frozen=True)
class CalEvent:
    id: str
    title: str
    start: datetime
    end: datetime
    all_day: bool = False
    location: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id, "title": self.title, "start": self.start.isoformat(), "end": self.end.isoformat(),
            "all_day": self.all_day, "location": self.location,
        }

    @staticmethod
    def from_dict(data: dict) -> "CalEvent":
        return CalEvent(
            id=str(data.get("id", "")), title=str(data.get("title", "")),
            start=datetime.fromisoformat(str(data["start"])), end=datetime.fromisoformat(str(data["end"])),
            all_day=bool(data.get("all_day")), location=str(data.get("location", "")),
        )


def _lang() -> str:
    return "tr" if language() == "tr" else "en"


def weekday_name(d: date, short: bool = False) -> str:
    return (WEEKDAYS_SHORT if short else WEEKDAYS)[_lang()][d.weekday()]


def month_name(d: date) -> str:
    return MONTHS[_lang()][d.month - 1]


def local_tz():
    return datetime.now().astimezone().tzinfo


def _key(text: str) -> str:
    low = text.strip().replace("İ", "i").replace("I", "ı").lower().translate(str.maketrans("çğıöşüâî", "cgiosuai"))
    return re.sub(r"[\s\-]+", "_", low)


def default_token_path() -> Path:
    return default_config_path().parent / "google_token.json"


def default_client_path() -> Path:
    return default_config_path().parent / "google_client.json"


def import_client_secret(src: Path, dest: Path | None = None) -> Path:
    data = json.loads(src.read_text(encoding="utf-8"))
    container = "installed" if "installed" in data else ("web" if "web" in data else "")
    info = data[container] if container else data
    if not isinstance(info, dict) or not info.get("client_id"):
        raise CalendarError("client_id")
    protected = protect_fields(info, _CLIENT_SECRET_FIELDS)
    stored = {**data, container: protected} if container else protected
    target = dest or default_client_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(stored, indent=2, ensure_ascii=False), encoding="utf-8")
    return target


def urllib_http(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def parse_when(text: str, now: datetime | None = None) -> tuple[datetime, bool]:
    raw = text.strip().replace("T", " ")
    tz = (now or datetime.now().astimezone()).tzinfo or local_tz()
    for fmt, all_day in (
        ("%Y-%m-%d %H:%M", False), ("%Y-%m-%d %H.%M", False), ("%d.%m.%Y %H:%M", False),
        ("%Y-%m-%d", True), ("%d.%m.%Y", True),
    ):
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=tz), all_day
    try:
        parsed = datetime.fromisoformat(text.strip())
    except ValueError as exc:
        raise ValueError(text) from exc
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=tz)), False


def parse_duration(text: str) -> float | None:
    key = _key(text)
    if key in _ALL_DAY_WORDS:
        return None
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)_?(dk|dakika|min|mins|minutes?|m|sa|saat|h|hours?)?", key)
    if not m:
        raise ValueError(text)
    value = float(m.group(1).replace(",", "."))
    unit = m.group(2) or "dk"
    if unit in ("sa", "saat", "h", "hour", "hours"):
        value *= 60.0
    if value <= 0:
        raise ValueError(text)
    return value


def event_body(title: str, start: datetime, end: datetime, all_day: bool, location: str = "") -> dict[str, object]:
    body: dict[str, object] = {"summary": title.strip()}
    if all_day:
        body["start"] = {"date": start.date().isoformat()}
        body["end"] = {"date": max(end.date(), start.date() + timedelta(days=1)).isoformat()}
    else:
        body["start"] = {"dateTime": start.isoformat()}
        body["end"] = {"dateTime": end.isoformat()}
    if location.strip():
        body["location"] = location.strip()
    return body


def parse_add(arg: str, now: datetime | None = None) -> dict[str, object]:
    parts = [p.strip() for p in arg.split("|")]
    if len(parts) < 3 or not parts[0] or not parts[2]:
        raise ValueError(arg)
    start, date_only = parse_when(parts[0], now)
    minutes = parse_duration(parts[1] or "60") if parts[1] or not date_only else None
    all_day = minutes is None
    end = start + timedelta(days=1) if all_day else start + timedelta(minutes=minutes)
    return event_body(parts[2], start, end, all_day, parts[3] if len(parts) > 3 else "")


def parse_update(arg: str, current: CalEvent, now: datetime | None = None) -> dict[str, object]:
    parts = [p.strip() for p in arg.split("|")] + [""] * 5
    _, when, dur, title, location = parts[:5]
    if not any((when, dur, title, location)):
        raise ValueError(arg)
    patch: dict[str, object] = {}
    if when or dur:
        if when:
            start, date_only = parse_when(when, now)
        else:
            start, date_only = current.start, current.all_day
        if dur:
            minutes = parse_duration(dur)
        elif date_only:
            minutes = None
        elif current.all_day:
            minutes = 60.0
        else:
            minutes = max(1.0, (current.end - current.start).total_seconds() / 60.0)
        all_day = minutes is None
        end = start + timedelta(days=1) if all_day else start + timedelta(minutes=minutes)
        body = event_body(title or current.title, start, end, all_day)
        patch["start"], patch["end"] = body["start"], body["end"]
    if title:
        patch["summary"] = title
    if location:
        patch["location"] = location
    return patch


def view_range(arg: str, now: datetime | None = None) -> tuple[str, datetime, datetime]:
    now = now or datetime.now().astimezone()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    key = _key(arg)
    if key in _TODAY_WORDS:
        return "today", today, today + timedelta(days=1)
    if key in _TOMORROW_WORDS:
        return "tomorrow", today + timedelta(days=1), today + timedelta(days=2)
    if key in _WEEK_WORDS:
        return "week", today, today + timedelta(days=7)
    day, _ = parse_when(arg, now)
    day = day.replace(hour=0, minute=0, second=0, microsecond=0)
    return "day", day, day + timedelta(days=1)


def parse_event(item: dict) -> CalEvent:
    tz = local_tz()
    start_raw = item.get("start") or {}
    end_raw = item.get("end") or {}
    if "date" in start_raw:
        start = datetime.fromisoformat(start_raw["date"]).replace(tzinfo=tz)
        end = datetime.fromisoformat(end_raw.get("date", start_raw["date"])).replace(tzinfo=tz)
        all_day = True
    else:
        start = datetime.fromisoformat(start_raw["dateTime"]).astimezone(tz)
        end = datetime.fromisoformat(end_raw.get("dateTime", start_raw["dateTime"])).astimezone(tz)
        all_day = False
    return CalEvent(
        id=str(item.get("id", "")), title=str(item.get("summary") or "").strip() or "—",
        start=start, end=end, all_day=all_day, location=str(item.get("location") or "").strip(),
    )


def find_event(events: list[CalEvent], ref: str) -> CalEvent:
    ref = ref.strip().strip("[]#")
    if not ref:
        raise CalendarError("empty")
    for ev in events:
        if ev.id == ref:
            return ev
    key = _key(ref)
    hits = [ev for ev in events if key and key in _key(ev.title)]
    if len(hits) == 1:
        return hits[0]
    raise CalendarError("ambiguous" if hits else "missing")


def next_event(events: list[CalEvent], now: datetime) -> tuple[CalEvent | None, float, bool]:
    for ev in sorted(events, key=lambda e: e.start):
        if ev.all_day:
            continue
        if ev.start <= now < ev.end:
            return ev, (ev.end - now).total_seconds(), True
        if ev.start > now:
            return ev, (ev.start - now).total_seconds(), False
    return None, 0.0, False


def day_counts(events: list[CalEvent], first: date, days: int = 7) -> list[int]:
    counts = [0] * days
    for ev in events:
        last = ev.end - timedelta(seconds=1) if ev.end > ev.start else ev.start
        d = ev.start.date()
        while d <= last.date():
            idx = (d - first).days
            if 0 <= idx < days:
                counts[idx] += 1
            d += timedelta(days=1)
    return counts


def fmt_countdown(seconds: float) -> str:
    s = max(0, int(seconds))
    if s >= 86400:
        return f"{s // 86400}d {s // 3600 % 24:02d}h" if _lang() == "en" else f"{s // 86400}g {s // 3600 % 24:02d}s"
    return f"{s // 3600:02d}:{s // 60 % 60:02d}"


def fmt_span(ev: CalEvent) -> str:
    if ev.all_day:
        return "ALL DAY" if _lang() == "en" else "TÜM GÜN"
    return f"{ev.start:%H:%M}–{ev.end:%H:%M}"


def context_lines(events: list[CalEvent]) -> list[str]:
    out = []
    for ev in sorted(events, key=lambda e: e.start):
        when = f"{ev.start:%Y-%m-%d} {weekday_name(ev.start.date(), short=True)} {fmt_span(ev)}"
        tail = f" @ {ev.location}" if ev.location else ""
        out.append(f"[{ev.id}] {when} {ev.title}{tail}")
    return out


def payload(mode: str, first: datetime, events: list[CalEvent], pending: str = "", error: str = "", connected: bool = True) -> str:
    return json.dumps({
        "mode": mode, "first": first.date().isoformat(), "events": [e.to_dict() for e in events],
        "pending": pending, "error": error, "connected": connected,
    }, ensure_ascii=False)


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if "code" not in query and "error" not in query:
            self.send_response(404)
            self.end_headers()
            return
        self.server.result = {k: v[0] for k, v in query.items()}
        text = "K.I.T.T. // Google Calendar connected. You can close this tab." if "code" in query else "K.I.T.T. // Google Calendar was not connected."
        page = f"<html><body style='background:#0b0b0e;color:#ff2626;font-family:Consolas;padding:40px'>{text}</body></html>"
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        return


class GoogleCalendar:
    def __init__(
        self,
        client_path: str,
        calendar_id: str = "primary",
        token_path: Path | None = None,
        http: HttpFn = urllib_http,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client_path = client_path
        self.calendar_id = calendar_id or "primary"
        self.token_path = token_path or default_token_path()
        self._http = http
        self._clock = clock

    @property
    def configured(self) -> bool:
        return bool(self.client_path) and Path(self.client_path).is_file()

    @property
    def connected(self) -> bool:
        return bool(self._load_token().get("refresh_token"))

    def _client(self) -> tuple[str, str]:
        if not self.configured:
            raise NotConnected("client")
        data = json.loads(Path(self.client_path).read_text(encoding="utf-8"))
        info = data.get("installed") or data.get("web") or data
        client_id = unprotect(str(info.get("client_id", "")))
        if not client_id:
            raise CalendarError("client_id")
        return client_id, unprotect(str(info.get("client_secret", "")))

    def _load_token(self) -> dict:
        try:
            raw = json.loads(self.token_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        decrypted, had_plain = unprotect_fields(raw, _TOKEN_SECRET_FIELDS)
        if had_plain:
            try:
                self._save_token(decrypted)
            except OSError:
                pass
        return decrypted

    def _save_token(self, token: dict) -> None:
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        stored = protect_fields(token, _TOKEN_SECRET_FIELDS)
        self.token_path.write_text(json.dumps(stored), encoding="utf-8")

    def disconnect(self) -> None:
        try:
            self.token_path.unlink()
        except OSError:
            pass

    def auth_url(self, redirect_uri: str, state: str, challenge: str) -> str:
        client_id, _ = self._client()
        return AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPE,
            "access_type": "offline", "prompt": "consent", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256",
        })

    def _post_token(self, fields: dict[str, str]) -> dict:
        status, raw = self._http(
            "POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"},
            urllib.parse.urlencode(fields).encode("utf-8"),
        )
        try:
            data = json.loads(raw or b"{}")
        except ValueError as exc:
            raise CalendarError(f"HTTP {status}") from exc
        if status >= 400 or "access_token" not in data:
            raise CalendarError(str(data.get("error_description") or data.get("error") or status))
        return data

    def _store(self, data: dict, refresh_token: str = "") -> None:
        self._save_token({
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token") or refresh_token,
            "expires_at": self._clock() + float(data.get("expires_in", 3600)),
        })

    def exchange_code(self, code: str, redirect_uri: str, verifier: str) -> None:
        client_id, secret = self._client()
        fields = {
            "code": code, "client_id": client_id, "redirect_uri": redirect_uri,
            "grant_type": "authorization_code", "code_verifier": verifier,
        }
        if secret:
            fields["client_secret"] = secret
        self._store(self._post_token(fields))

    def authorize(self, open_url: Callable[[str], object] = webbrowser.open, timeout: float = 180.0) -> None:
        self._client()
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
        state = secrets.token_urlsafe(16)
        server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
        server.timeout = 1.0
        server.result = {}
        redirect = f"http://127.0.0.1:{server.server_port}/"
        try:
            open_url(self.auth_url(redirect, state, challenge))
            deadline = time.monotonic() + timeout
            while not server.result and time.monotonic() < deadline:
                server.handle_request()
        finally:
            server.server_close()
        result = server.result
        if not result:
            raise CalendarError("timeout")
        if result.get("state") != state:
            raise CalendarError("state")
        if "code" not in result:
            raise CalendarError(result.get("error", "denied"))
        self.exchange_code(result["code"], redirect, verifier)

    def _access_token(self, force: bool = False) -> str:
        token = self._load_token()
        if not token.get("refresh_token"):
            raise NotConnected("token")
        if force or float(token.get("expires_at", 0)) - 60 <= self._clock():
            client_id, secret = self._client()
            fields = {"client_id": client_id, "refresh_token": token["refresh_token"], "grant_type": "refresh_token"}
            if secret:
                fields["client_secret"] = secret
            data = self._post_token(fields)
            self._store(data, token["refresh_token"])
            return data["access_token"]
        return str(token["access_token"])

    def _request(self, method: str, path: str, query: dict[str, str] | None = None, body: dict | None = None) -> dict:
        url = f"{API_URL}/calendars/{urllib.parse.quote(self.calendar_id, safe='')}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        payload_bytes = json.dumps(body).encode("utf-8") if body is not None else None
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._access_token(force=attempt > 0)}"}
            if payload_bytes is not None:
                headers["Content-Type"] = "application/json"
            status, raw = self._http(method, url, headers, payload_bytes)
            if status == 401 and attempt == 0:
                continue
            if status >= 400:
                try:
                    msg = json.loads(raw).get("error", {}).get("message", "")
                except (ValueError, AttributeError):
                    msg = ""
                raise CalendarError(msg or f"HTTP {status}")
            try:
                return json.loads(raw) if raw else {}
            except ValueError as exc:
                raise CalendarError(f"HTTP {status}") from exc
        raise CalendarError("HTTP 401")

    def list_events(self, start: datetime, end: datetime, limit: int = 50) -> list[CalEvent]:
        data = self._request("GET", "/events", {
            "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
            "orderBy": "startTime", "maxResults": str(limit),
        })
        return [parse_event(item) for item in data.get("items", []) if item.get("status") != "cancelled"]

    def create_event(self, body: dict) -> CalEvent:
        return parse_event(self._request("POST", "/events", {"sendUpdates": "none"}, body))

    def update_event(self, event_id: str, patch: dict) -> CalEvent:
        return parse_event(self._request("PATCH", f"/events/{urllib.parse.quote(event_id, safe='')}", {"sendUpdates": "none"}, patch))

    def delete_event(self, event_id: str) -> None:
        self._request("DELETE", f"/events/{urllib.parse.quote(event_id, safe='')}", {"sendUpdates": "none"})
