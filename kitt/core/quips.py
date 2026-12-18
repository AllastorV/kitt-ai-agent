from __future__ import annotations

import ctypes
import random
import time
from datetime import datetime

from kitt.core.naming import fill
from kitt.core.i18n import language

_LINES = {
    "kitt": {
        "late": (
            "@ad, saat {saat}. İnsan uykusu üzerine verilerim endişe verici.",
            "Gecenin bu saatinde yazılan kodun hata oranı belirgin biçimde artıyor, @ad. Sadece söylüyorum.",
            "Saat {saat}. Ben uyumam, ama senin için aynısını söyleyemem.",
        ),
        "fail_streak": (
            "Üst üste {n} başarısız görev. İstatistiksel olarak umut azalıyor, @ad.",
            "{n}. hata. Belki yaklaşımı değiştirmenin zamanı gelmiştir.",
        ),
        "focus_quit": (
            "Takibi {planned} dakikalık plandan {actual} dakikada bıraktın. Not ettim, yargılamıyorum. Fazla.",
            "Erken pes ettin, @ad. Tarayıcım bunu da kaydetti.",
        ),
    },
    "karr": {
        "late": (
            "Saat {saat} ve hâlâ buradasın. Yorgun beyinden çıkan kodu yarın ben mi düzelteceğim?",
            "Gece {saat}. Verimliliğin şu an benim bekleme modumdan düşük, @ad.",
        ),
        "fail_streak": (
            "{n} hata üst üste. K.I.T.T. bunu nazikçe söylerdi. Ben söylemeyeceğim.",
            "{n}. başarısızlık. Plan kötü, @ad, ajanlar değil.",
        ),
        "focus_quit": (
            "{planned} dakika dedin, {actual} dakika dayandın. Etkileyici değil.",
            "Odak süren benim ilk prototipimin pil ömründen kısa, @ad.",
        ),
    },
}


_LINES_EN = {
    "kitt": {
        "late": (
            "@ad, it is {saat}. My data on human sleep is concerning.",
            "Code written at this hour has a noticeably higher error rate, @ad. Just saying.",
            "It is {saat}. I don't sleep, but I can't say the same for you.",
        ),
        "fail_streak": (
            "{n} failed tasks in a row. Statistically, hope is fading, @ad.",
            "Failure number {n}. Perhaps it is time to change the approach.",
        ),
        "focus_quit": (
            "You left a {planned}-minute focus session after {actual} minutes. Noted, not judged. Much.",
            "You gave up early, @ad. My scanner recorded that too.",
        ),
    },
    "karr": {
        "late": (
            "It is {saat} and you are still here. Am I supposed to fix your tired code tomorrow?",
            "{saat} at night. Your productivity is below my standby mode, @ad.",
        ),
        "fail_streak": (
            "{n} failures in a row. K.I.T.T. would say it gently. I won't.",
            "Failure number {n}. The plan is bad, @ad, not the agents.",
        ),
        "focus_quit": (
            "You said {planned} minutes and lasted {actual}. Not impressive.",
            "Your focus span is shorter than my first prototype's battery life, @ad.",
        ),
    },
}

def idle_seconds() -> float:
    class _LastInput(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = _LastInput()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return max(0.0, (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0)


class Quips:
    def __init__(self, cooldown_s: float = 1200.0, clock=time.monotonic, rng: random.Random | None = None) -> None:
        self._cooldown = cooldown_s
        self._clock = clock
        self._rng = rng or random.Random()
        self._last = -1e9
        self._late_night_said = ""
        self._fails = 0

    def _say(self, persona: str, kind: str, **fmt: object) -> str | None:
        now = self._clock()
        if now - self._last < self._cooldown:
            return None
        self._last = now
        table = _LINES_EN if language() == "en" else _LINES
        lines = table.get(persona, table["kitt"])[kind]
        return fill(self._rng.choice(lines).format(**fmt))

    def on_user_input(self, when: datetime, persona: str = "kitt") -> str | None:
        if not 1 <= when.hour < 5:
            return None
        night = when.date().isoformat()
        if self._late_night_said == night:
            return None
        line = self._say(persona, "late", saat=f"{when:%H:%M}")
        if line:
            self._late_night_said = night
        return line

    def on_agent_result(self, ok: bool, persona: str = "kitt") -> str | None:
        if ok:
            self._fails = 0
            return None
        self._fails += 1
        if self._fails < 3:
            return None
        return self._say(persona, "fail_streak", n=self._fails)

    def on_focus_stop(self, planned_min: float, actual_min: float, persona: str = "kitt") -> str | None:
        if planned_min <= 0 or actual_min >= planned_min * 0.5:
            return None
        return self._say(persona, "focus_quit", planned=round(planned_min), actual=max(1, round(actual_min)))
