from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect

DOCK_SIZE = 96
DOCK_TOP = 4
DOCK_MS = 520
DOCK_HEADROOM = DOCK_TOP + DOCK_SIZE - 8


def dock_pos(screen: QRect, window: int) -> QPoint:
    return QPoint(screen.x() + (screen.width() - window) // 2, screen.top() + DOCK_TOP - (window - DOCK_SIZE) // 2)
