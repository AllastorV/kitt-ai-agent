from __future__ import annotations

import json
from typing import Any

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from kitt.core.i18n import t
from kitt.ui.hud_tools import _Panel


class IntegrationsView(_Panel):
    panel_height = 420

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self._services: list[tuple[str, bool, str]] = []
        self._heading = ""
        self._rows: list[str] = []

    def set_services(self, services: list[tuple[str, bool, str]]) -> None:
        self._services = list(services)
        self.update()

    def load(self, payload: str) -> None:
        text = (payload or "").strip()
        if not text:
            self.update()
            return
        try:
            data = json.loads(text)
        except ValueError:
            self._heading = t("SERVİS ÇIKTISI")
            self._rows = [line.strip() for line in text.replace(";", "\n").splitlines() if line.strip()][:10]
            self._note(self._heading)
            self.update()
            return
        if isinstance(data, dict):
            if isinstance(data.get("services"), list):
                self._services = [
                    (str(s.get("name", "")), bool(s.get("active")), str(s.get("detail", "")))
                    for s in data["services"]
                    if isinstance(s, dict)
                ]
            if data.get("heading"):
                self._heading = str(data["heading"])
                self._note(self._heading.upper())
            if isinstance(data.get("rows"), list):
                self._rows = [str(r) for r in data["rows"][:10]]
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor(9, 10, 14))

        y = 10.0
        if self._services:
            p.setFont(QFont("Segoe UI Semibold", 8))
            p.setPen(self.accent)
            p.drawText(QRectF(12, y, w - 24, 16), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), t("BAĞLI SERVİSLER"))
            y += 20
            cols = 2
            cw = (w - 30) / cols
            for idx, (name, active, detail) in enumerate(self._services[:10]):
                col = idx % cols
                row = idx // cols
                rx = 12 + col * (cw + 6)
                ry = y + row * 30
                card = QRectF(rx, ry, cw, 25)
                cp = QPainterPath()
                cp.addRoundedRect(card, 4, 4)
                p.fillPath(cp, QColor(18, 20, 28))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 120) if active else QColor(42, 46, 58), 1))
                p.drawPath(cp)
                dot = QColor(72, 204, 126) if active else QColor(90, 96, 112)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(dot)
                p.drawEllipse(int(rx + 8), int(ry + 9), 7, 7)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setFont(QFont("Segoe UI Semibold", 8))
                p.setPen(QColor(235, 238, 245) if active else QColor(128, 134, 150))
                label = f"{name} · {detail}" if detail else name
                p.drawText(QRectF(rx + 20, ry, cw - 24, 25), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), label[:26])
            y += ((min(len(self._services), 10) + 1) // 2) * 30 + 10

        if self._rows:
            p.setFont(QFont("Segoe UI Semibold", 8))
            p.setPen(self.accent)
            p.drawText(QRectF(12, y, w - 24, 16), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), (self._heading or t("SONUÇLAR")).upper())
            y += 20
            p.setFont(QFont("Segoe UI", 9))
            for item in self._rows:
                if y + 26 > h - 8:
                    break
                row_rect = QRectF(12, y, w - 24, 24)
                rp = QPainterPath()
                rp.addRoundedRect(row_rect, 4, 4)
                p.fillPath(rp, QColor(16, 18, 25))
                p.setPen(QColor(228, 232, 240))
                p.drawText(row_rect.adjusted(8, 0, -8, 0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), item[:68])
                y += 28
        elif not self._services:
            p.setFont(QFont("Segoe UI", 9))
            p.setPen(QColor(150, 156, 170))
            p.drawText(QRectF(16, 20, w - 32, h - 40), int(Qt.AlignmentFlag.AlignCenter), t("Ayarlar'dan MCP, OBS, GitHub, Gmail veya Spotify bağla."))
        p.end()
