from __future__ import annotations

import re
import time
from typing import Callable

from kitt.core.i18n import t
from kitt.core.rules import redact
from kitt.core.windows import WindowInfo, fold

MAX_AGE_S = 900.0
_THIS = r"(?:bunu|sunu|bu pencereyi|bu sayfayi|bu dosyayi|this|it|this window|this page)"
_VERBS = {
    "kaydet": "save", "save": "save",
    "kapat": "close", "close": "close",
    "kucult": "min", "minimize": "min", "simge durumuna kucult": "min",
    "buyut": "max", "tam ekran yap": "max", "maximize": "max",
    "yenile": "refresh", "refresh": "refresh", "reload": "refresh",
    "sola yasla": "left", "sola al": "left", "snap left": "left",
    "saga yasla": "right", "saga al": "right", "snap right": "right",
    "one getir": "focus", "ac": "focus", "focus": "focus",
}
_VERB_RE = "|".join(sorted((re.escape(v) for v in _VERBS), key=len, reverse=True))
_LEAD = r"(?:(?:hey )?(?:kitt|karr) )?(?:lutfen |please )?"
_PATTERNS = (
    re.compile(rf"^{_LEAD}{_THIS} ({_VERB_RE})(?: lutfen| please)?$"),
    re.compile(rf"^{_LEAD}({_VERB_RE}) {_THIS}(?: lutfen| please)?$"),
)


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", fold(text)).split())


def deictic_verb(text: str) -> str:
    cleaned = _norm(text)
    for pattern in _PATTERNS:
        match = pattern.match(cleaned)
        if match:
            return _VERBS[match.group(1)]
    return ""


def window_query(win: WindowInfo) -> str:
    name = win.process.rsplit(".", 1)[0] if win.process else ""
    return name or win.title


def deictic_steps(text: str, win: WindowInfo | None) -> list[tuple[str, str]] | None:
    verb = deictic_verb(text)
    if not verb or win is None:
        return None
    target = window_query(win)
    focus = ("window_focus", target)
    return {
        "save": [focus, ("key_combo", "ctrl+s")],
        "refresh": [focus, ("key_combo", "f5")],
        "close": [("window_close", target)],
        "min": [("window_min", target)],
        "max": [("window_max", target)],
        "left": [("window_snap", f"{target} sol")],
        "right": [("window_snap", f"{target} sag")],
        "focus": [focus],
    }[verb]


class ActiveWindow:
    def __init__(self, probe: Callable[[], WindowInfo | None], clock: Callable[[], float] = time.monotonic) -> None:
        self._probe = probe
        self._clock = clock
        self._last: tuple[WindowInfo, float] | None = None

    def refresh(self) -> WindowInfo | None:
        try:
            info = self._probe()
        except Exception:
            info = None
        if info is not None and info.title:
            self._last = (info, self._clock())
        return self.current()

    def current(self) -> WindowInfo | None:
        if self._last is None or self._clock() - self._last[1] > MAX_AGE_S:
            return None
        return self._last[0]

    def context_line(self) -> str:
        win = self.current()
        if win is None:
            return ""
        title = redact(" ".join(win.title.split())[:90])
        return t("Kullanıcının aktif penceresi: {app} ({title}). \"Bunu\" ve \"bu\" bu pencereyi kasteder.", app=window_query(win), title=title)
