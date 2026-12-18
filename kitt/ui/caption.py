from __future__ import annotations

import time

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from kitt.core.i18n import t

KITT_ACCENT = QColor(255, 60, 60)
KARR_ACCENT = QColor(255, 196, 26)
USER_ACCENT = QColor(170, 170, 178)
TYPE_CPS = 55.0
FADE_S = 0.25
MAX_W = 1100
H = 64
LINE_H = 24
MAX_LINES = 2


def tail_fit(fm: QFontMetricsF, text: str, width: float, lines: int = MAX_LINES) -> str:
    def fits(chunk: str) -> bool:
        rect = fm.boundingRect(QRectF(0, 0, width, 1000), int(Qt.TextFlag.TextWordWrap), chunk)
        return round(rect.height() / fm.lineSpacing()) <= lines

    if fits(text):
        return text
    words = text.split(" ")
    lo, hi = 1, len(words)
    while lo < hi:
        mid = (lo + hi) // 2
        if fits("…" + " ".join(words[mid:])):
            hi = mid
        else:
            lo = mid + 1
    return "…" + " ".join(words[lo:])


def hold_seconds(text: str) -> float:
    return max(3.5, min(12.0, 2.0 + len(text) * 0.055))


class CaptionBar(QWidget):
    _sig = pyqtSignal(str, str)

    def __init__(self, bus=None, clock=time.monotonic) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._clock = clock
        self._font = QFont("Segoe UI", 13)
        self._label_font = QFont("Segoe UI Semibold", 9)
        self.enabled = True
        self.karr = False
        self.who = ""
        self.text = ""
        self._start = 0.0
        self._until = 0.0
        self._sig.connect(self._set)
        if bus is not None:
            bus.subscribe_mode(lambda name, value: self._sig.emit("_mode", f"{name}|{value}"))
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    def user(self, text: str) -> None:
        self._sig.emit("user", text)

    def reply(self, text: str) -> None:
        self._sig.emit("reply", text)

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        if not on:
            self.who = ""
            self.hide()

    def _set(self, kind: str, text: str) -> None:
        if kind == "_mode":
            name, _, value = text.partition("|")
            if name == "karr":
                self.karr = float(value) >= 0.5
            return
        if not self.enabled or not text.strip():
            return
        self.who = "user" if kind == "user" else "kitt"
        self.text = " ".join(text.split())
        now = self._clock()
        self._start = now
        self._until = now + len(self.text) / TYPE_CPS + (30.0 if kind == "user" else hold_seconds(self.text))
        self._place()
        self.show()
        self.update()

    def label(self) -> str:
        if self.who == "user":
            return t("SEN")
        return "K.A.R.R." if self.karr else "K.I.T.T."

    def accent(self) -> QColor:
        if self.who == "user":
            return USER_ACCENT
        return KARR_ACCENT if self.karr else KITT_ACCENT

    def visible_text(self) -> str:
        n = int((self._clock() - self._start) * TYPE_CPS)
        return self.text[: max(0, n)]

    def opacity(self) -> float:
        now = self._clock()
        if not self.who:
            return 0.0
        fade_in = min(1.0, (now - self._start) / FADE_S)
        fade_out = min(1.0, max(0.0, (self._until - now) / FADE_S))
        return max(0.0, min(fade_in, fade_out))

    def label_width(self) -> float:
        return QFontMetricsF(self._label_font).horizontalAdvance(self.label()) + 18

    def text_box(self, width: int | None = None) -> tuple[float, int]:
        avail = (width if width is not None else self.width()) - self.label_width() - 72
        fm = QFontMetricsF(self._font)
        full = fm.horizontalAdvance(self.text) + 6
        if full <= avail:
            return full, 1
        rect = fm.boundingRect(QRectF(0, 0, avail, 1000), int(Qt.TextFlag.TextWordWrap), self.text)
        return avail, min(MAX_LINES, max(2, round(rect.height() / fm.lineSpacing())))

    def _place(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        w = min(MAX_W, area.width() - 80)
        _, lines = self.text_box(w)
        self.setGeometry(area.left() + (area.width() - w) // 2, area.top() + 28, w, H + (lines - 1) * LINE_H)

    def _tick(self) -> None:
        if self.who and self._clock() >= self._until:
            self.who = ""
            self.hide()
            return
        if self.isVisible():
            self.update()

    def paintEvent(self, ev) -> None:
        if not self.who:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self.opacity())
        acc = self.accent()
        lw = self.label_width()
        text_w, lines = self.text_box()
        w = text_w + lw + 64
        h = H - 12 + (lines - 1) * LINE_H
        r = QRectF((self.width() - w) / 2, 6, w, h)
        radius = min(h, H - 12) / 2
        p.setPen(QPen(QColor(acc.red(), acc.green(), acc.blue(), 150), 1.2))
        p.setBrush(QColor(8, 8, 11, 225))
        p.drawRoundedRect(r, radius, radius)
        head = QRectF(r.left(), r.top(), lw + 36, H - 12)
        if self.who == "user":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 60, 60, 200))
            p.drawEllipse(QRectF(r.left() + 18, head.center().y() - 5, 10, 10))
        p.setPen(acc)
        p.setFont(self._label_font)
        p.drawText(QRectF(r.left() + 36, head.top(), lw, head.height()), Qt.AlignmentFlag.AlignVCenter, self.label())
        p.setPen(QColor(236, 234, 230))
        p.setFont(self._font)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        if lines > 1:
            flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
            body = QRectF(r.left() + 36 + lw, r.top() + 10, text_w, h - 14)
        else:
            body = QRectF(r.left() + 36 + lw, r.top(), text_w, h)
        shown = tail_fit(QFontMetricsF(self._font), self.visible_text(), body.width()) if lines > 1 else self.visible_text()
        p.drawText(body, int(flags), shown)
        p.end()
