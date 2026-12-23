from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect

ORB_SIZE = 230
ORB_SCALE_MIN = 0.5
ORB_SCALE_MAX = 2.0
DOCK_SIZE = 96
DOCK_TOP = 4
DOCK_MS = 520
DOCK_HEADROOM = DOCK_TOP + DOCK_SIZE - 8


def orb_percent(scale: float) -> int:
    return round(100 * min(ORB_SCALE_MAX, max(ORB_SCALE_MIN, scale)))


def orb_px(scale: float) -> int:
    return round(ORB_SIZE * orb_percent(scale) / 100)


def resized_pos(pos: QPoint, old: int, new: int, area: QRect) -> QPoint:
    x = pos.x() + (old - new) // 2
    y = pos.y() + (old - new) // 2
    return QPoint(
        max(area.x(), min(x, area.x() + area.width() - new)),
        max(area.y(), min(y, area.y() + area.height() - new)),
    )


def dock_pos(screen: QRect, window: int) -> QPoint:
    return QPoint(screen.x() + (screen.width() - window) // 2, screen.top() + DOCK_TOP - (window - DOCK_SIZE) // 2)
