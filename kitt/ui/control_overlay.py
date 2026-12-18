from __future__ import annotations

import ctypes
import sys

from PyQt6.QtCore import QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from kitt.core.i18n import t
from kitt.ui.caption import KARR_ACCENT, KITT_ACCENT

WDA_EXCLUDEFROMCAPTURE = 0x11
BORDER = 4
LINGER_MS = 600
STOPPED_MS = 1200


def persona_color(persona: str) -> QColor:
    return QColor(KARR_ACCENT if persona == "karr" else KITT_ACCENT)


def persona_title(persona: str) -> str:
    return "K.A.R.R." if persona == "karr" else "K.I.T.T."


class ControlOverlay(QWidget):
    _sig_state = pyqtSignal(bool, str)
    _sig_stopped = pyqtSignal()
    _sig_step = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.persona = "kitt"
        self.stopped = False
        self.excluded = False
        self.step = ""
        self._title_font = QFont("Segoe UI Semibold", 11)
        self._hint_font = QFont("Segoe UI", 10)
        self._step_font = QFont("Segoe UI", 10)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self._sig_state.connect(self._apply_state)
        self._sig_stopped.connect(self._apply_stopped)
        self._sig_step.connect(self._apply_step)

    def set_state(self, active: bool, persona: str) -> None:
        self._sig_state.emit(active, persona)

    def show_stopped(self) -> None:
        self._sig_stopped.emit()

    def set_step(self, text: str) -> None:
        self._sig_step.emit(text)

    def _apply_step(self, text: str) -> None:
        if text or not self.stopped:
            self.step = text
        if self.isVisible():
            self.update()

    def _apply_state(self, active: bool, persona: str) -> None:
        if not active:
            if not self.stopped:
                self._hide_timer.start(LINGER_MS)
            return
        self._hide_timer.stop()
        self.persona = persona
        self.stopped = False
        self._cover_screens()
        self.show()
        self.raise_()
        self._exclude_from_capture()
        self.update()

    def _apply_stopped(self) -> None:
        if not self.isVisible():
            return
        self.stopped = True
        self.update()
        self._hide_timer.start(STOPPED_MS)

    def hideEvent(self, event) -> None:
        self.stopped = False
        super().hideEvent(event)

    def _cover_screens(self) -> None:
        area = QRect()
        for screen in QGuiApplication.screens():
            area = area.united(screen.geometry())
        self.setGeometry(area)

    def _exclude_from_capture(self) -> None:
        if sys.platform != "win32":
            return
        try:
            self.excluded = bool(ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), WDA_EXCLUDEFROMCAPTURE))
        except Exception:
            self.excluded = False

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = persona_color(self.persona)
        origin = self.geometry().topLeft()
        for screen in QGuiApplication.screens():
            rect = screen.geometry().translated(-origin)
            self._paint_frame(painter, QRectF(rect), color)
        primary = QGuiApplication.primaryScreen()
        if primary is not None:
            self._paint_label(painter, QRectF(primary.geometry().translated(-origin)), color)
        painter.end()

    def _paint_frame(self, painter: QPainter, rect: QRectF, color: QColor) -> None:
        for width, alpha in ((14, 26), (9, 48), (BORDER, 230)):
            glow = QColor(color)
            glow.setAlpha(alpha)
            pen = QPen(glow, width)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            inset = width / 2
            painter.drawRect(rect.adjusted(inset, inset, -inset, -inset))

    def _paint_label(self, painter: QPainter, screen: QRectF, color: QColor) -> None:
        title = persona_title(self.persona)
        hint = t("Durduruldu") if self.stopped else t("Durdurmak için Esc")
        step = "" if self.stopped else self.step
        title_w = QFontMetrics(self._title_font).horizontalAdvance(title)
        step_w = QFontMetrics(self._step_font).horizontalAdvance(step) if step else 0
        hint_w = QFontMetrics(self._hint_font).horizontalAdvance(hint)
        gap = 14
        width = title_w + hint_w + gap + 36 + (step_w + gap * 2 if step else 0)
        pill = QRectF(screen.center().x() - width / 2, screen.top() + BORDER + 6, width, 30)
        path = QPainterPath()
        path.addRoundedRect(pill, 6, 6)
        painter.fillPath(path, QColor(10, 11, 14, 225))
        painter.setPen(QPen(color, 1.2))
        painter.drawPath(path)
        painter.setFont(self._title_font)
        painter.setPen(color)
        text_rect = pill.adjusted(18, 0, -18, 0)
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), title)
        if step:
            painter.setFont(self._step_font)
            painter.setPen(QColor(245, 246, 248))
            step_rect = QRectF(text_rect.left() + title_w + gap * 2, text_rect.top(), step_w, text_rect.height())
            painter.drawText(step_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), step)
        painter.setFont(self._hint_font)
        painter.setPen(QColor(170, 176, 186))
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), hint)
