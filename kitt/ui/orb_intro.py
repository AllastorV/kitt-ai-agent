from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect

INTRO_DELAY_MS = 3000
INTRO_GLIDE_MS = 900
INTRO_MARGIN = 24


def intro_positions(area: QRect, w: int, h: int, margin: int = INTRO_MARGIN) -> tuple[QPoint, QPoint]:
    center = QPoint(area.left() + (area.width() - w) // 2, area.top() + (area.height() - h) // 2)
    corner = QPoint(area.left() + area.width() - w - margin, area.top() + margin)
    return center, corner


def should_glide(visible: bool, screensaver: bool, dragging: bool, pos: QPoint, center: QPoint | None) -> bool:
    return visible and not screensaver and not dragging and center is not None and pos == center
