from __future__ import annotations

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

from kitt.ui.range_model import RangeModel

_HANDLE = 7.0
_TRACK = QColor("#2B313C")
_FILL = QColor("#C41E28")
_RING = QColor("#E03540")
_KNOB = QColor("#0D0F13")


class RangeSlider(QWidget):
    valuesChanged = pyqtSignal(int, int)

    def __init__(self, minimum: int = 0, maximum: int = 100, low: int = 0, high: int = 100, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._model = RangeModel(minimum, maximum, low, high)
        self._drag: str | None = None
        self._focus_handle = "low"
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(24)

    def sizeHint(self) -> QSize:
        return QSize(200, 24)

    def values(self) -> tuple[int, int]:
        return self._model.low, self._model.high

    def setValues(self, low: int, high: int) -> None:
        before = self.values()
        self._model.set_values(low, high)
        self._changed(before)

    def _span(self) -> tuple[float, float]:
        return _HANDLE + 1, self.width() - _HANDLE - 1

    def _changed(self, before: tuple[int, int]) -> None:
        self.update()
        if self.values() != before:
            self.valuesChanged.emit(*self.values())

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        start, end = self._span()
        cy = self.height() / 2
        p.fillRect(QRectF(start, cy - 2, end - start, 4), _TRACK)
        lo = self._model.to_pos(self._model.low, start, end)
        hi = self._model.to_pos(self._model.high, start, end)
        p.fillRect(QRectF(lo, cy - 2, hi - lo, 4), _FILL)
        for name, x in (("low", lo), ("high", hi)):
            ring = _RING if self.hasFocus() and name == self._focus_handle else _FILL
            p.setPen(QPen(ring, 2))
            p.setBrush(_KNOB)
            p.drawEllipse(QRectF(x - _HANDLE, cy - _HANDLE, _HANDLE * 2, _HANDLE * 2))
        p.end()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        start, end = self._span()
        x = event.position().x()
        self._drag = self._model.pick(x, start, end)
        self._focus_handle = self._drag
        before = self.values()
        self._model.move(self._drag, self._model.to_value(x, start, end))
        self._changed(before)

    def mouseMoveEvent(self, event) -> None:
        if self._drag is None:
            return
        start, end = self._span()
        before = self.values()
        self._model.move(self._drag, self._model.to_value(event.position().x(), start, end))
        self._changed(before)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag = None

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key.Key_Tab and self._focus_handle == "low":
            self._focus_handle = "high"
            self.update()
            return
        if key == Qt.Key.Key_Backtab and self._focus_handle == "high":
            self._focus_handle = "low"
            self.update()
            return
        delta = {Qt.Key.Key_Left: -1, Qt.Key.Key_Down: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: 1,
                 Qt.Key.Key_PageDown: -10, Qt.Key.Key_PageUp: 10}.get(key)
        if delta is None:
            super().keyPressEvent(event)
            return
        before = self.values()
        self._model.step(self._focus_handle, delta)
        self._changed(before)
