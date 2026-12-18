from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Callable

from kitt.core.i18n import t
from kitt.core.windows import fold

HA_ACTIONS = frozenset({"ha_on", "ha_off", "ha_toggle", "ha_state", "ha_scene"})
SENSITIVE_DOMAINS = frozenset({"lock", "alarm_control_panel", "cover"})
_SENSITIVE_WORDS = ("garaj", "garage", "kapi", "door", "kilit", "lock", "alarm")

Fetch = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


def _fetch(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""


class HomeAssistant:
    def __init__(self, url: str, token: str, fetch: Fetch = _fetch) -> None:
        self._url = url.rstrip("/")
        self._token = token
        self._fetch = fetch
        self._states: list[dict] = []

    def update(self, url: str, token: str) -> None:
        self._url = url.rstrip("/")
        self._token = token
        self._states = []

    @property
    def configured(self) -> bool:
        return bool(self._url and self._token) and self._url.startswith(("http://", "https://"))

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}

    def states(self, refresh: bool = False) -> list[dict]:
        if refresh or not self._states:
            code, body = self._fetch("GET", f"{self._url}/api/states", self._headers(), None)
            if code != 200:
                raise ConnectionError(code)
            data = json.loads(body.decode("utf-8") or "[]")
            self._states = [s for s in data if isinstance(s, dict) and "entity_id" in s]
        return self._states

    def find(self, query: str) -> dict | None:
        q = fold(query)
        if not q:
            return None
        best = None
        for state in self.states():
            eid = state["entity_id"]
            name = fold(str(state.get("attributes", {}).get("friendly_name", "")))
            if q == fold(eid) or q == name:
                return state
            if best is None and (q in name or q in fold(eid)):
                best = state
        return best

    def is_sensitive(self, state: dict) -> bool:
        eid = state["entity_id"]
        if eid.split(".")[0] in SENSITIVE_DOMAINS:
            return True
        name = fold(eid + " " + str(state.get("attributes", {}).get("friendly_name", "")))
        return any(w in name for w in _SENSITIVE_WORDS)

    def label(self, state: dict) -> str:
        return str(state.get("attributes", {}).get("friendly_name") or state["entity_id"])

    def call(self, action: str, state: dict) -> tuple[bool, str]:
        eid = state["entity_id"]
        domain = eid.split(".")[0]
        if action == "ha_state":
            unit = state.get("attributes", {}).get("unit_of_measurement", "")
            return True, t("{name}: {value}", name=self.label(state), value=f"{state.get('state', '?')} {unit}".strip())
        if action == "ha_scene":
            service = ("scene", "turn_on") if domain == "scene" else ("script", "turn_on")
        elif domain == "lock":
            service = ("lock", "unlock" if action == "ha_off" else "lock")
        elif domain == "cover":
            service = ("cover", "open_cover" if action == "ha_on" else "close_cover" if action == "ha_off" else "toggle")
        else:
            service = ("homeassistant", {"ha_on": "turn_on", "ha_off": "turn_off"}.get(action, "toggle"))
        body = json.dumps({"entity_id": eid}).encode("utf-8")
        code, _ = self._fetch("POST", f"{self._url}/api/services/{service[0]}/{service[1]}", self._headers(), body)
        self._states = []
        return (True, "") if code in (200, 201) else (False, t("Home Assistant komutu kabul etmedi."))
