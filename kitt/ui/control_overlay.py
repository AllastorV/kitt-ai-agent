from __future__ import annotations

import ctypes
import sys
import time

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from kitt.core.i18n import t
from kitt.core.step_labels import STATUS_TEXTS
from kitt.ui.caption import KARR_ACCENT, KITT_ACCENT
from kitt.ui.orb_dock import DOCK_HEADROOM
from kitt.ui.overlay_math import GLIDE_MS, POINTER_HOLD_MS, badge_box, glide, native_to_logical, rect_to_logical

WDA_EXCLUDEFROMCAPTURE = 0x11
BORDER = 4
LINGER_MS = 600
STOPPED_MS = 1200
LABEL_HOLD_MS = 3500
BADGE_HOLD_MS = 20000
STATUS_HOLD_MS = 600
STATUS_SETTLE_MS = 150


def persona_color(persona: str) -> QColor:
    return QColor(KARR_ACCENT if persona == "karr" else KITT_ACCENT)


def persona_title(persona: str) -> str:
    return "K.A.R.R." if persona == "karr" else "K.I.T.T."


def _exclude_window(widget: QWidget, on: bool = True) -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(int(widget.winId()), WDA_EXCLUDEFROMCAPTURE if on else 0))
    except Exception:
        return False


def tag_box(tip: QPointF, width: float, bounds: QRectF, height: float = 20, reserve: float = 0) -> QRectF:
    left, top = tip.x() + 16, tip.y() + 24
    if left + max(width, reserve) + 1 > bounds.right():
        left = tip.x() - 16 - width
    if top + height + 1 > bounds.bottom():
        top = tip.y() - 4 - height
    return QRectF(round(left) + 0.5, round(top) + 0.5, width, height)


class _ScreenOverlay(QWidget):
    def __init__(self, owner: "ControlOverlay") -> None:
        super().__init__(None)
        self._owner = owner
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

    def paintEvent(self, event) -> None:
        self._owner._paint_on(self, show_label=False)


class ControlOverlay(QWidget):
    _sig_state = pyqtSignal(bool, str)
    _sig_stopped = pyqtSignal()
    _sig_step = pyqtSignal(str)
    _sig_marks = pyqtSignal(list)
    _sig_point = pyqtSignal(int, int, bool)
    _sig_label = pyqtSignal(str)
    _sig_status = pyqtSignal(str, bool)
    _sig_waiting = pyqtSignal(float)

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
        self.status = ""
        self.waiting = False
        self._busy = False
        self._next_status = ""
        self._action_shown = 0.0
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._show_status)
        self._waiting_timer = QTimer(self)
        self._waiting_timer.setSingleShot(True)
        self._waiting_timer.timeout.connect(lambda: self._apply_waiting(0.0))
        self.framed = False
        self.headroom = 0
        self._dock_k = 0.0
        self.callout = ""
        self._extras: list[_ScreenOverlay] = []
        self.marks: list[tuple[int, tuple[float, float, float, float]]] = []
        self.pointer: tuple[float, float] | None = None
        self.owned = False
        self._glide_from: tuple[float, float] | None = None
        self._glide_to: tuple[float, float] | None = None
        self._glide_start = 0.0
        self._badge_font = QFont("Segoe UI Semibold", 9)
        self._glide_timer = QTimer(self)
        self._glide_timer.setInterval(16)
        self._glide_timer.timeout.connect(self._glide_tick)
        self._pointer_timer = QTimer(self)
        self._pointer_timer.setSingleShot(True)
        self._pointer_timer.timeout.connect(self._drop_pointer)
        self._label_timer = QTimer(self)
        self._label_timer.setSingleShot(True)
        self._label_timer.timeout.connect(self._drop_label)
        self._marks_timer = QTimer(self)
        self._marks_timer.setSingleShot(True)
        self._marks_timer.timeout.connect(self._drop_marks)
        self._title_font = QFont("Segoe UI Semibold", 11)
        self._hint_font = QFont("Segoe UI", 10)
        self._step_font = QFont("Segoe UI", 10)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self._sig_state.connect(self._apply_state)
        self._sig_stopped.connect(self._apply_stopped)
        self._sig_step.connect(self._apply_step)
        self._sig_marks.connect(self._apply_marks)
        self._sig_point.connect(self._apply_point)
        self._sig_label.connect(self._apply_label)
        self._sig_status.connect(self._apply_status)
        self._sig_waiting.connect(self._apply_waiting)

    def set_state(self, active: bool, persona: str) -> None:
        self._sig_state.emit(active, persona)

    def show_stopped(self) -> None:
        self._sig_stopped.emit()

    def set_step(self, text: str) -> None:
        self._sig_step.emit(text)

    def set_marks(self, marks: list) -> None:
        self._sig_marks.emit(list(marks))

    def point_to(self, x: int, y: int, owned: bool = False) -> None:
        self._sig_point.emit(int(x), int(y), owned)

    def show_label(self, text: str) -> None:
        self._sig_label.emit(str(text))

    def set_status(self, text: str, busy: bool = False) -> None:
        self._sig_status.emit(text, busy)

    def set_waiting(self, seconds: float) -> None:
        self._sig_waiting.emit(float(seconds))

    def _apply_status(self, text: str, busy: bool = False) -> None:
        self._next_status = text
        self._busy = busy
        if busy:
            self._status_timer.stop()
            self._action_shown = time.monotonic()
            self._show_status()
            return
        held = (time.monotonic() - self._action_shown) * 1000
        self._status_timer.start(int(max(STATUS_SETTLE_MS, STATUS_HOLD_MS - held)))

    def _show_status(self) -> None:
        text = t("Onay bekliyor…") if self.waiting and not self._busy else self._next_status
        if text != self.status:
            self.status = text
            self._sync_update()

    def _apply_waiting(self, seconds: float) -> None:
        self.waiting = seconds > 0
        if self.waiting:
            self._waiting_timer.start(int(seconds * 1000))
            if self.owned:
                self._pointer_timer.stop()
        else:
            self._waiting_timer.stop()
            if self.pointer is not None and not self.framed and not self._glide_timer.isActive():
                self._pointer_timer.start(POINTER_HOLD_MS)
        if not self._status_timer.isActive():
            self._show_status()

    def follow_dock(self, k: float) -> None:
        before = (self.headroom, self._status_opacity())
        self._dock_k = max(0.0, k)
        if k > 0:
            self.headroom = DOCK_HEADROOM
        elif k < 0 or not self.callout:
            self.headroom = 0
        if (self.headroom, self._status_opacity()) != before:
            self.update()

    def _status_opacity(self) -> float:
        return min(1.0, max(0.0, self._dock_k * 10 - 9)) if self.headroom else 1.0

    def _screens(self) -> list[tuple[float, float, float, float, float]]:
        return [
            (s.geometry().left(), s.geometry().top(), s.geometry().width(), s.geometry().height(), s.devicePixelRatio())
            for s in QGuiApplication.screens()
        ]

    def _local(self, x: float, y: float) -> QPointF:
        origin = self.geometry().topLeft()
        return QPointF(x - origin.x(), y - origin.y())

    def _sync_update(self) -> None:
        self.update()
        for pane in self._extras:
            pane.update()

    def _apply_marks(self, marks: list) -> None:
        screens = self._screens()
        self.marks = [(n, rect_to_logical(rect, screens)) for n, rect in marks]
        if self.marks:
            self._reveal()
            self._marks_timer.start(BADGE_HOLD_MS)
        else:
            self._marks_timer.stop()
            self._maybe_hide()
        self._sync_update()

    def _drop_marks(self) -> None:
        self.marks = []
        self._maybe_hide()
        self._sync_update()

    def _apply_point(self, x: int, y: int, owned: bool = False) -> None:
        self.owned = owned
        target = native_to_logical(x, y, self._screens())
        self._glide_from = self.pointer or target
        self._glide_to = target
        self._glide_start = time.monotonic()
        self.pointer = self._glide_from
        self._reveal()
        self._pointer_timer.stop()
        self._glide_timer.start()

    def _glide_tick(self) -> None:
        if self._glide_from is None or self._glide_to is None:
            self._glide_timer.stop()
            return
        progress = (time.monotonic() - self._glide_start) * 1000 / GLIDE_MS
        self.pointer = glide(self._glide_from, self._glide_to, progress)
        if progress >= 1:
            self._glide_timer.stop()
            if not (self.owned and (self.framed or self.waiting)):
                self._pointer_timer.start(POINTER_HOLD_MS)
        self._sync_update()

    def _drop_pointer(self) -> None:
        self.pointer = None
        self._glide_from = self._glide_to = None
        self._maybe_hide()
        self._sync_update()

    def _apply_label(self, text: str) -> None:
        self.callout = text.strip()
        if not self.framed and self._dock_k == 0:
            self.headroom = 0
        if self.callout:
            self._reveal()
            self._label_timer.start(LABEL_HOLD_MS)
        else:
            self._label_timer.stop()
            self._maybe_hide()
        self._sync_update()

    def _drop_label(self) -> None:
        self.callout = ""
        if not self.framed and self._dock_k == 0:
            self.headroom = 0
        self._maybe_hide()
        self._sync_update()

    def _reveal(self) -> None:
        self._hide_timer.stop()
        self.stopped = False
        if not self.isVisible():
            self._cover_screens()
            self.show()
            self._exclude_from_capture()
            for pane in self._extras:
                pane.show()
                _exclude_window(pane)

    def _maybe_hide(self) -> None:
        if not self.framed and not self.marks and self.pointer is None and not self.callout:
            self._hide_timer.start(LINGER_MS)

    def _apply_step(self, text: str) -> None:
        if text or not self.stopped:
            self.step = text
        if self.isVisible():
            self._sync_update()

    def _apply_state(self, active: bool, persona: str) -> None:
        if not active:
            self.framed = False
            if self.pointer is not None and not self._glide_timer.isActive() and not (self.owned and self.waiting):
                self._pointer_timer.start(POINTER_HOLD_MS)
            if not self.stopped:
                self._maybe_hide()
            self._sync_update()
            return
        self._hide_timer.stop()
        if self.owned:
            self._pointer_timer.stop()
        self.persona = persona
        self.stopped = False
        self.framed = True
        self._cover_screens()
        self.show()
        self.raise_()
        self._exclude_from_capture()
        for pane in self._extras:
            pane.show()
            pane.raise_()
            _exclude_window(pane)
        self._sync_update()

    def _apply_stopped(self) -> None:
        if not self.isVisible():
            return
        self.stopped = True
        self._sync_update()
        self._hide_timer.start(STOPPED_MS)

    def hideEvent(self, event) -> None:
        self.stopped = False
        self.framed = False
        for pane in self._extras:
            pane.hide()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        for pane in self._extras:
            pane.close()
        self._extras.clear()
        super().closeEvent(event)

    def _cover_screens(self) -> None:
        screens = QGuiApplication.screens()
        primary = QGuiApplication.primaryScreen() or (screens[0] if screens else None)
        if primary is not None:
            self.setGeometry(primary.geometry())
        others = [s for s in screens if s is not primary]
        while len(self._extras) > len(others):
            self._extras.pop().close()
        while len(self._extras) < len(others):
            self._extras.append(_ScreenOverlay(self))
        for pane, screen in zip(self._extras, others):
            pane.setGeometry(screen.geometry())

    def _exclude_from_capture(self) -> None:
        self.excluded = _exclude_window(self)

    def paintEvent(self, event) -> None:
        self._paint_on(self, show_label=True)

    def _paint_on(self, widget: QWidget, show_label: bool) -> None:
        painter = QPainter(widget)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = persona_color(self.persona)
        origin = widget.geometry().topLeft()
        bounds = QRectF(0, 0, widget.width(), widget.height())
        if self.framed or self.stopped:
            self._paint_frame(painter, bounds, color)
            if show_label:
                painter.setOpacity(self._status_opacity())
                self._paint_label(painter, bounds, color)
                painter.setOpacity(1.0)
        if show_label and self.callout:
            self._paint_callout(painter, bounds, color)
        self._paint_marks(painter, color, origin)
        self._paint_pointer(painter, color, origin)
        painter.end()

    def _paint_callout(self, painter: QPainter, screen: QRectF, color: QColor) -> None:
        painter.setFont(self._title_font)
        text_w = QFontMetrics(self._title_font).horizontalAdvance(self.callout)
        width = min(screen.width() - 40, text_w + 36)
        top = screen.top() + (self.headroom + BORDER + 44 if (self.framed or self.stopped or self.headroom) else BORDER + 12)
        pill = QRectF(screen.center().x() - width / 2, top, width, 34)
        path = QPainterPath()
        path.addRoundedRect(pill, 8, 8)
        painter.fillPath(path, QColor(10, 11, 14, 235))
        painter.setPen(QPen(color, 1.4))
        painter.drawPath(path)
        painter.setPen(QColor(245, 246, 248))
        painter.drawText(pill.adjusted(14, 0, -14, 0), int(Qt.AlignmentFlag.AlignCenter), self.callout)

    def _paint_marks(self, painter: QPainter, color: QColor, origin=None) -> None:
        if not self.marks:
            return
        if origin is None:
            origin = self.geometry().topLeft()
        painter.setFont(self._badge_font)
        for number, rect in self.marks:
            top_left = QPointF(rect[0] - origin.x(), rect[1] - origin.y())
            bottom_right = QPointF(rect[2] - origin.x(), rect[3] - origin.y())
            outline = QColor(color)
            outline.setAlpha(150)
            painter.setPen(QPen(outline, 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(top_left, bottom_right))
            left, top, size, _ = badge_box((top_left.x(), top_left.y(), bottom_right.x(), bottom_right.y()))
            label = str(number)
            width = max(size, QFontMetrics(self._badge_font).horizontalAdvance(label) + 10)
            box = QRectF(left, top, width, size)
            path = QPainterPath()
            path.addRoundedRect(box, 5, 5)
            painter.fillPath(path, color)
            painter.setPen(QColor(10, 11, 14))
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), label)

    def _paint_pointer(self, painter: QPainter, color: QColor, origin=None) -> None:
        if self.pointer is None:
            return
        if origin is None:
            origin = self.geometry().topLeft()
        center = QPointF(self.pointer[0] - origin.x(), self.pointer[1] - origin.y())
        if self.owned:
            self._paint_arrow(painter, center, color)
            return
        halo = QColor(color)
        halo.setAlpha(60)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(center, 16, 16)
        painter.setBrush(color)
        painter.drawEllipse(center, 6, 6)

    def _paint_arrow(self, painter: QPainter, tip: QPointF, color: QColor) -> None:
        arrow = QPainterPath(tip)
        for dx, dy in ((0, 22), (5.5, 17), (9.5, 25.5), (13.5, 23.5), (9.5, 15.5), (16.5, 15.5)):
            arrow.lineTo(tip + QPointF(dx, dy))
        arrow.closeSubpath()
        painter.setBrush(color)
        for shade, width in ((QColor(10, 11, 14), 3.6), (QColor(245, 246, 248), 1.6)):
            pen = QPen(shade, width)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(arrow)
        bounds = QRectF(painter.window())
        if not (bounds.left() <= tip.x() < bounds.right() and bounds.top() <= tip.y() < bounds.bottom()):
            return
        painter.setBrush(Qt.BrushStyle.NoBrush)
        label = persona_title(self.persona)
        painter.setFont(self._badge_font)
        status = t("Durduruldu") if self.stopped else self.status
        metrics = QFontMetrics(self._badge_font)
        name_w = metrics.horizontalAdvance(label)
        width = name_w + 16 + (metrics.horizontalAdvance(status) + 8 if status else 0)
        tag = QPainterPath()
        box = tag_box(tip, width, bounds, reserve=name_w + 24 + max(metrics.horizontalAdvance(t(text)) for text in STATUS_TEXTS))
        tag.addRoundedRect(box, 5, 5)
        painter.fillPath(tag, QColor(10, 11, 14, 235))
        painter.setPen(QPen(color, 1))
        painter.drawPath(tag)
        painter.setPen(color if status else QColor(245, 246, 248))
        text_box = box.adjusted(8, 0, 0, 0)
        painter.drawText(text_box, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), label)
        if status:
            painter.setPen(QColor(245, 246, 248))
            painter.drawText(text_box.adjusted(name_w + 8, 0, 0, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), status)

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
        pill = QRectF(screen.center().x() - width / 2, screen.top() + self.headroom + BORDER + 6, width, 30)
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
            step_rect = QRectF(text_rect.left() + title_w + gap * 1.5, text_rect.top(), step_w, text_rect.height())
            painter.drawText(step_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), step)
        painter.setFont(self._hint_font)
        painter.setPen(QColor(170, 176, 186))
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), hint)
