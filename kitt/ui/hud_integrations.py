from __future__ import annotations

import json
from typing import Any, Callable

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from kitt.core.i18n import t
from kitt.ui.hud_tools import _Panel


class IntegrationsView(_Panel):
    panel_height = 456

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self._services: list[dict[str, Any]] = []
        self._heading = ""
        self._rows: list[str] = []
        self._expanded: str | None = None
        self._hover_key = ""
        self._hits: list[tuple[QRectF, str, Any]] = []
        self.on_toggle: Callable[[str, bool], None] | None = None

    def set_services(self, services: list[tuple[str, bool, str]] | list[dict[str, Any]]) -> None:
        out: list[dict[str, Any]] = []
        for item in services:
            if isinstance(item, dict):
                out.append(self._norm_service(item))
            elif isinstance(item, (tuple, list)) and len(item) >= 3:
                out.append(
                    self._norm_service({"name": item[0], "active": item[1], "detail": item[2]})
                )
        self._services = out
        self._refresh_note()
        self.update()

    def _norm_service(self, raw: dict[str, Any]) -> dict[str, Any]:
        name = str(raw.get("name", ""))
        sid = str(raw.get("id") or name.lower().replace(" ", "_"))
        active = bool(raw.get("active"))
        enabled = bool(raw.get("enabled", active))
        children = []
        if isinstance(raw.get("children"), list):
            for ch in raw["children"]:
                if isinstance(ch, dict):
                    cname = str(ch.get("name", ""))
                    cid = str(ch.get("id") or f"{sid}:{cname.lower()}")
                    cact = bool(ch.get("active"))
                    children.append({
                        "id": cid,
                        "name": cname,
                        "active": cact,
                        "enabled": bool(ch.get("enabled", cact)),
                        "detail": str(ch.get("detail", "")),
                    })
        return {
            "id": sid,
            "name": name,
            "active": active,
            "enabled": enabled,
            "detail": str(raw.get("detail", "")),
            "expandable": bool(raw.get("expandable") or children),
            "empty_hint": str(raw.get("empty_hint", "")),
            "children": children,
        }

    def _refresh_note(self) -> None:
        if self._services:
            active = sum(1 for s in self._services if s.get("active"))
            self._note(t("{n} AKTİF · ENTEGRASYON", n=active))
        elif self._heading:
            self._note(self._heading.upper())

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
                    self._norm_service(s) for s in data["services"] if isinstance(s, dict)
                ]
            if data.get("heading"):
                self._heading = str(data["heading"])
            if isinstance(data.get("rows"), list):
                self._rows = [str(r) for r in data["rows"][:10]]
            if self._expanded and not any(s["id"] == self._expanded for s in self._services):
                self._expanded = None
            self._refresh_note()
        self.update()

    def _find_service(self, sid: str) -> dict[str, Any] | None:
        for svc in self._services:
            if svc["id"] == sid:
                return svc
        return None

    def _toggle_local(self, target_id: str, new_state: bool) -> None:
        if target_id.endswith(":*"):
            group_id = target_id[:-2]
            group = self._find_service(group_id)
            if group is not None:
                group["enabled"] = new_state
                for ch in group["children"]:
                    ch["enabled"] = new_state
                    ch["active"] = new_state
                on = sum(1 for ch in group["children"] if ch["enabled"])
                group["active"] = new_state and on > 0
                if group["children"]:
                    group["detail"] = f"{on}/{len(group['children'])}"
            self._refresh_note()
            return
        for svc in self._services:
            if svc["id"] == target_id:
                svc["enabled"] = new_state
                svc["active"] = new_state
                self._refresh_note()
                return
            for ch in svc["children"]:
                if ch["id"] == target_id:
                    ch["enabled"] = new_state
                    ch["active"] = new_state
                    on = sum(1 for item in svc["children"] if item["enabled"])
                    svc["enabled"] = on > 0
                    svc["active"] = on > 0
                    svc["detail"] = f"{on}/{len(svc['children'])}"
                    self._refresh_note()
                    return

    def _hit_at(self, pos: QPointF) -> tuple[str, Any] | None:
        for rect, kind, payload in self._hits:
            if rect.contains(pos):
                return kind, payload
        return None

    def mouseMoveEvent(self, ev) -> None:
        hit = self._hit_at(ev.position())
        key = f"{hit[0]}:{hit[1]}" if hit else ""
        self.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.ArrowCursor)
        if key != self._hover_key:
            self._hover_key = key
            self.update()

    def leaveEvent(self, ev) -> None:
        if self._hover_key:
            self._hover_key = ""
            self.update()
        super().leaveEvent(ev)

    def mousePressEvent(self, ev) -> None:
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        hit = self._hit_at(ev.position())
        if not hit:
            return
        kind, payload = hit
        if kind == "expand":
            self._expanded = None if self._expanded == payload else str(payload)
            self.update()
            return
        if kind == "close_drawer":
            self._expanded = None
            self.update()
            return
        if kind == "toggle":
            target_id, new_state = payload
            self._toggle_local(target_id, new_state)
            if self.on_toggle is not None:
                self.on_toggle(target_id, new_state)
            self.update()

    def _draw_pill(self, p: QPainter, rect: QRectF, text: str, on: bool, accent: QColor) -> None:
        pp = QPainterPath()
        pp.addRoundedRect(rect, 3, 3)
        if on:
            p.fillPath(pp, QColor(72, 204, 126, 36))
            p.setPen(QPen(QColor(72, 204, 126, 170), 1))
        else:
            p.fillPath(pp, QColor(34, 38, 48, 150))
            p.setPen(QPen(QColor(78, 84, 98, 160), 1))
        p.drawPath(pp)
        p.setFont(QFont("Segoe UI Semibold", 7))
        p.setPen(QColor(118, 232, 162) if on else QColor(138, 144, 160))
        p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        self._hits = []
        a = self.accent

        y = 4.0
        if self._services:
            p.setFont(QFont("Segoe UI Semibold", 8))
            p.setPen(a)
            p.drawText(QRectF(12, y, w - 24, 16), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), t("BAĞLI SERVİSLER"))
            p.setFont(QFont("Segoe UI", 7))
            p.setPen(QColor(132, 138, 152))
            p.drawText(QRectF(12, y, w - 24, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), t("Aç/kapa için tıkla"))
            y += 20
            cols = 2
            cw = (w - 30) / cols
            for idx, svc in enumerate(self._services[:12]):
                col = idx % cols
                row = idx // cols
                rx = 12 + col * (cw + 6)
                ry = y + row * 30
                card = QRectF(rx, ry, cw, 25)
                sid = svc["id"]
                active = bool(svc["active"])
                enabled = bool(svc["enabled"])
                expandable = bool(svc["expandable"])
                is_open = self._expanded == sid
                hit_kind = "expand" if expandable else "toggle"
                hit_payload: Any = sid if expandable else (sid, not enabled)
                self._hits.append((card, hit_kind, hit_payload))
                hovered = self._hover_key == f"{hit_kind}:{hit_payload}"

                cp = QPainterPath()
                cp.addRoundedRect(card, 4, 4)
                p.fillPath(cp, QColor(24, 26, 36, 225) if (hovered or is_open) else QColor(18, 20, 28, 205))
                p.setBrush(Qt.BrushStyle.NoBrush)
                if is_open:
                    border = QColor(a.red(), a.green(), a.blue(), 220)
                elif hovered:
                    border = QColor(a.red(), a.green(), a.blue(), 175)
                elif active:
                    border = QColor(a.red(), a.green(), a.blue(), 120)
                else:
                    border = QColor(42, 46, 58)
                p.setPen(QPen(border, 1.2 if (is_open or hovered) else 1.0))
                p.drawPath(cp)

                dot = QColor(72, 204, 126) if active else (QColor(212, 162, 58) if enabled and not expandable else QColor(90, 96, 112))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(dot)
                p.drawEllipse(int(rx + 8), int(ry + 9), 7, 7)
                p.setBrush(Qt.BrushStyle.NoBrush)

                p.setFont(QFont("Segoe UI Semibold", 8))
                p.setPen(QColor(235, 238, 245) if (active or enabled) else QColor(128, 134, 150))
                label = f"{svc['name']} · {svc['detail']}" if svc["detail"] else svc["name"]
                right_pad = 40
                text_w = max(40.0, cw - 22 - right_pad)
                elided = p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(text_w))
                p.drawText(QRectF(rx + 20, ry, text_w, 25), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)

                if expandable:
                    chev = QRectF(rx + cw - 24, ry + 4, 18, 17)
                    p.setFont(QFont("Segoe UI Semibold", 9))
                    p.setPen(a if is_open else QColor(185, 190, 204))
                    p.drawText(chev, int(Qt.AlignmentFlag.AlignCenter), "▾" if is_open else "▸")
                else:
                    pill = QRectF(rx + cw - 36, ry + 5, 30, 15)
                    self._draw_pill(p, pill, t("AÇIK") if enabled else t("KAPALI"), enabled, a)
            y += ((min(len(self._services), 12) + 1) // 2) * 30 + 8

        drawer_group = self._find_service(self._expanded) if self._expanded else None
        if drawer_group is not None:
            box = QRectF(12, y, w - 24, max(64.0, h - y - 6))
            bp = QPainterPath()
            bp.addRoundedRect(box, 5, 5)
            p.fillPath(bp, QColor(14, 16, 22, 235))
            p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 135), 1))
            p.drawPath(bp)
            p.fillRect(QRectF(box.left(), box.top() + 4, 3, box.height() - 8), a)

            hy = box.top() + 6
            children = drawer_group["children"]
            p.setFont(QFont("Segoe UI Semibold", 8))
            p.setPen(a)
            title = f"{drawer_group['name'].upper()} · {drawer_group['detail']}" if drawer_group["detail"] else drawer_group["name"].upper()
            p.drawText(QRectF(box.left() + 10, hy, box.width() - 130, 18), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), title)

            close_rect = QRectF(box.right() - 24, hy, 18, 18)
            self._hits.append((close_rect, "close_drawer", drawer_group["id"]))
            p.setFont(QFont("Segoe UI Semibold", 8))
            p.setPen(QColor(210, 214, 224) if self._hover_key == f"close_drawer:{drawer_group['id']}" else QColor(140, 146, 160))
            p.drawText(close_rect, int(Qt.AlignmentFlag.AlignCenter), "✕")

            if children:
                any_on = any(c["enabled"] for c in children)
                all_rect = QRectF(box.right() - 108, hy + 1, 78, 16)
                all_payload = (f"{drawer_group['id']}:*", not any_on)
                self._hits.append((all_rect, "toggle", all_payload))
                self._draw_pill(p, all_rect, t("TÜMÜ KAPAT") if any_on else t("TÜMÜ AÇ"), not any_on, a)

            ry = hy + 24
            if not children:
                p.setFont(QFont("Segoe UI", 8))
                p.setPen(QColor(150, 156, 170))
                hint = drawer_group["empty_hint"] or t("Ayarlar'dan bu grup için servis ekle.")
                p.drawText(QRectF(box.left() + 12, ry + 6, box.width() - 24, 36), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap), hint)
            else:
                for ch in children:
                    if ry + 24 > box.bottom() - 4:
                        break
                    rrect = QRectF(box.left() + 8, ry, box.width() - 16, 22)
                    t_payload = (ch["id"], not ch["enabled"])
                    self._hits.append((rrect, "toggle", t_payload))
                    hov = self._hover_key == f"toggle:{t_payload}"
                    rp = QPainterPath()
                    rp.addRoundedRect(rrect, 3, 3)
                    p.fillPath(rp, QColor(26, 29, 40, 230) if hov else QColor(19, 21, 29, 200))
                    if hov:
                        p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 150), 1))
                        p.drawPath(rp)
                    dot = QColor(72, 204, 126) if ch["active"] else (QColor(212, 162, 58) if ch["enabled"] else QColor(90, 96, 112))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(dot)
                    p.drawEllipse(int(rrect.left() + 8), int(rrect.top() + 7.5), 7, 7)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setFont(QFont("Segoe UI Semibold", 8))
                    p.setPen(QColor(236, 240, 248) if ch["enabled"] else QColor(128, 134, 150))
                    name_text = f"{ch['name']}  ·  {ch['detail']}" if ch["detail"] else ch["name"]
                    p.drawText(rrect.adjusted(22, 0, -48, 0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), p.fontMetrics().elidedText(name_text, Qt.TextElideMode.ElideRight, int(rrect.width() - 70)))
                    pill = QRectF(rrect.right() - 38, rrect.top() + 3.5, 32, 15)
                    self._draw_pill(p, pill, t("AÇIK") if ch["enabled"] else t("KAPALI"), ch["enabled"], a)
                    ry += 26
        elif self._rows:
            p.setFont(QFont("Segoe UI Semibold", 8))
            p.setPen(a)
            p.drawText(QRectF(12, y, w - 24, 16), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), (self._heading or t("SONUÇLAR")).upper())
            y += 20
            p.setFont(QFont("Segoe UI", 9))
            for item in self._rows:
                if y + 26 > h - 8:
                    break
                row_rect = QRectF(12, y, w - 24, 24)
                rp = QPainterPath()
                rp.addRoundedRect(row_rect, 4, 4)
                p.fillPath(rp, QColor(16, 18, 25, 200))
                p.setPen(QColor(228, 232, 240))
                p.drawText(row_rect.adjusted(8, 0, -8, 0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), item[:68])
                y += 28
        elif not self._services:
            p.setFont(QFont("Segoe UI", 9))
            p.setPen(QColor(150, 156, 170))
            p.drawText(QRectF(16, 20, w - 32, h - 40), int(Qt.AlignmentFlag.AlignCenter), t("Ayarlar'dan MCP, OBS, GitHub, Gmail veya Spotify bağla."))
        p.end()
