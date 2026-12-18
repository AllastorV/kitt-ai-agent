from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF

from kitt.core.gcal import CalEvent, day_counts, fmt_countdown, fmt_span, month_name, next_event, weekday_name
from kitt.core.i18n import t
from kitt.ui.hud_more import _Live, font, seven_segment

ROW_H = 46.0
STRIP_TOP = 74.0
LIST_TOP = 122.0
DAY_FROM = 7
DAY_TO = 23


def visible_rows(events: list[CalEvent], now: datetime, slots: int) -> tuple[list[CalEvent], int]:
    ordered = sorted(events, key=lambda e: (e.start, not e.all_day))
    if len(ordered) > slots:
        ordered = [e for e in ordered if e.end > now] or ordered
    if len(ordered) > slots:
        return ordered[: max(1, slots - 1)], len(ordered) - max(1, slots - 1)
    return ordered, 0


class CalendarView(_Live):
    panel_height = 440

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.mode = "today"
        self.first = date.today()
        self.events: list[CalEvent] = []
        self.pending = ""
        self.connected = True
        self.loaded = False
        self.on_delete = None
        self._delete_rect: QRectF | None = None
        self._note(t("YÜKLENİYOR"))

    def load(self, raw: str) -> None:
        try:
            data = json.loads(raw)
            events = [CalEvent.from_dict(e) for e in data.get("events", [])]
            first = date.fromisoformat(str(data.get("first")))
        except (ValueError, KeyError, TypeError):
            return
        self.mode = str(data.get("mode", "today"))
        self.first = first
        self.events = events
        self.pending = str(data.get("pending", ""))
        self.connected = bool(data.get("connected", True))
        self.loaded = True
        self._note(self._label())
        self.update()

    def _label(self) -> str:
        if not self.connected:
            return "GOOGLE CALENDAR"
        word = {"today": t("BUGÜN"), "tomorrow": t("YARIN"), "week": t("BU HAFTA")}.get(self.mode)
        return f"{word or f'{self.first.day} {month_name(self.first).upper()}'} · GOOGLE CALENDAR"

    def mousePressEvent(self, ev) -> None:
        if self._delete_rect is not None and self._delete_rect.contains(ev.position()) and self.pending:
            target, self.pending = self.pending, ""
            self._note(t("SİLİNİYOR"))
            if self.on_delete is not None:
                self.on_delete(target)
            self.update()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        a = self.accent
        w = float(self.width())
        now = datetime.now().astimezone()
        self._delete_rect = None
        if not self.connected:
            self._paint_offline(p, a, w)
        elif self.loaded:
            self._paint_top(p, a, w, now)
            if self.mode == "week":
                self._paint_week(p, a, w, now)
            else:
                self._paint_day(p, a, w, now)
            self._paint_rows(p, a, w, now)
        p.end()

    def _paint_offline(self, p: QPainter, a: QColor, w: float) -> None:
        mid = self.height() / 2.0
        p.setFont(font(10.5, bold=True))
        p.setPen(QColor(235, 232, 228, 150))
        p.drawText(QRectF(0, mid - 30, w, 22), Qt.AlignmentFlag.AlignCenter, t("GOOGLE TAKVİM BAĞLI DEĞİL"))
        p.setFont(font(8.5, bold=True))
        p.setPen(a)
        p.drawText(QRectF(0, mid - 4, w, 18), Qt.AlignmentFlag.AlignCenter, t("AYARLAR › TAKVİM › BAĞLAN"))
        n, seg = 24, w / 24
        for k in range(n):
            p.fillRect(QRectF(k * seg + 1, mid + 26, seg - 3, 4), QColor(a.red(), a.green(), a.blue(), 26))

    def _paint_top(self, p: QPainter, a: QColor, w: float, now: datetime) -> None:
        shown = now.date() if self.mode == "week" else self.first
        on = QColor(a.red(), a.green(), a.blue(), 255)
        off = QColor(a.red(), a.green(), a.blue(), 22)
        for i, ch in enumerate(f"{shown.day:02d}"):
            seven_segment(p, i * 34.0, 4.0, 26.0, 52.0, ch, on, off)
        p.setFont(font(12, bold=True))
        p.setPen(a)
        p.drawText(QRectF(76, 2, 200, 22), Qt.AlignmentFlag.AlignVCenter, weekday_name(shown).upper())
        p.setFont(font(9))
        p.setPen(QColor(220, 216, 212))
        p.drawText(QRectF(76, 24, 200, 18), Qt.AlignmentFlag.AlignVCenter, f"{month_name(shown).upper()} {shown.year}")
        p.setFont(font(8.5, bold=True))
        p.setPen(QColor(150, 146, 142))
        p.drawText(QRectF(76, 42, 200, 16), Qt.AlignmentFlag.AlignVCenter, t("{n} ETKİNLİK", n=len(self.events)))
        ev, secs, ongoing = next_event(self.events, now)
        right = QRectF(w - 150, 0, 150, 60)
        p.setFont(font(8, bold=True))
        p.setPen(QColor(150, 146, 142))
        p.drawText(QRectF(right.left(), 2, right.width(), 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   t("BİTİŞE") if ongoing else t("SIRADAKİ"))
        p.setFont(font(19, bold=True, mono=True))
        p.setPen(QColor(255, 255, 255) if ongoing else a)
        p.drawText(QRectF(right.left(), 16, right.width(), 28), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   fmt_countdown(secs) if ev else "--:--")
        if ev is not None:
            p.setFont(font(8.5))
            p.setPen(QColor(200, 196, 192))
            p.drawText(QRectF(right.left(), 44, right.width(), 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(ev.title, Qt.TextElideMode.ElideRight, int(right.width())))
        p.fillRect(QRectF(0, 64, w, 1), QColor(255, 255, 255, 18))

    def _paint_day(self, p: QPainter, a: QColor, w: float, now: datetime) -> None:
        hours = DAY_TO - DAY_FROM
        n = hours * 2
        seg = w / n
        bar_y = STRIP_TOP + 16
        p.setFont(font(7.5, mono=True))
        p.setPen(QColor(150, 146, 142))
        for h in range(DAY_FROM, DAY_TO + 1, 4):
            x = (h - DAY_FROM) * 2 * seg
            p.drawText(QRectF(x - 20, STRIP_TOP, 40, 14), Qt.AlignmentFlag.AlignCenter, f"{h:02d}")
        lit = [0] * n
        base = datetime.combine(self.first, time(DAY_FROM), now.tzinfo)
        for ev in self.events:
            if ev.all_day:
                continue
            for k in range(n):
                slot = base + timedelta(minutes=30 * k)
                if ev.start < slot + timedelta(minutes=30) and ev.end > slot:
                    lit[k] = 2 if ev.start <= now < ev.end else max(lit[k], 1)
        for k in range(n):
            rect = QRectF(k * seg + 1, bar_y, seg - 2, 12)
            if lit[k] == 2:
                p.fillRect(rect.adjusted(-1, -2, 1, 2), QColor(a.red(), a.green(), a.blue(), 110))
                p.fillRect(rect, QColor(255, 255, 255))
            elif lit[k]:
                p.fillRect(rect, QColor(a.red(), a.green(), a.blue(), 235))
            else:
                p.fillRect(rect, QColor(a.red(), a.green(), a.blue(), 26))
        if now.date() == self.first and DAY_FROM <= now.hour < DAY_TO:
            x = ((now.hour - DAY_FROM) + now.minute / 60.0) * 2 * seg
            p.setPen(QPen(QColor(255, 255, 255, 230), 2))
            p.drawLine(QPointF(x, bar_y - 4), QPointF(x, bar_y + 16))
            p.setBrush(QColor(255, 255, 255, 230))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 4, bar_y - 8), QPointF(x + 4, bar_y - 8), QPointF(x, bar_y - 3)]))
        all_day = [e for e in self.events if e.all_day]
        if all_day:
            p.setFont(font(8, bold=True))
            p.setPen(a)
            text = f"{t('TÜM GÜN')}: " + " · ".join(e.title for e in all_day)
            p.drawText(QRectF(0, bar_y + 16, w, 16), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(w)))

    def _paint_week(self, p: QPainter, a: QColor, w: float, now: datetime) -> None:
        counts = day_counts(self.events, self.first, 7)
        cell = w / 7
        for i, count in enumerate(counts):
            d = date.fromordinal(self.first.toordinal() + i)
            x = i * cell
            today = d == now.date()
            if today:
                p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 140), 1.2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(QRectF(x + 2, STRIP_TOP - 2, cell - 4, 42))
            p.setFont(font(8, bold=True))
            p.setPen(a if today else QColor(200, 196, 192))
            p.drawText(QRectF(x, STRIP_TOP, cell, 16), Qt.AlignmentFlag.AlignCenter, f"{weekday_name(d, short=True)} {d.day}")
            bw = (cell - 16) / 4
            for k in range(4):
                rect = QRectF(x + 8 + k * bw + 1, STRIP_TOP + 22, bw - 2, 8)
                if k < min(count, 4):
                    col = QColor(255, 255, 255) if k == 3 and count > 4 else QColor(a.red(), a.green(), a.blue(), 235)
                else:
                    col = QColor(a.red(), a.green(), a.blue(), 26)
                p.fillRect(rect, col)

    def _paint_rows(self, p: QPainter, a: QColor, w: float, now: datetime) -> None:
        slots = max(1, int((self.height() - LIST_TOP) // ROW_H))
        rows, more = visible_rows(self.events, now, slots)
        if not rows:
            p.setFont(font(10.0, bold=True))
            p.setPen(QColor(235, 232, 228, 110))
            p.drawText(QRectF(0, LIST_TOP, w, ROW_H), Qt.AlignmentFlag.AlignCenter, t("ETKİNLİK YOK"))
            return
        for i, ev in enumerate(rows):
            y = LIST_TOP + i * ROW_H
            ongoing = not ev.all_day and ev.start <= now < ev.end
            past = ev.end <= now
            p.fillRect(QRectF(0, y + 4, 3, ROW_H - 10), QColor(a.red(), a.green(), a.blue(), 255 if ongoing else 70 if past else 170))
            p.setFont(font(8, mono=True))
            p.setPen(QColor(120, 116, 112))
            p.drawText(QRectF(10, y + 2, 22, 20), Qt.AlignmentFlag.AlignVCenter, f"{i + 1:02d}")
            p.setFont(font(10, bold=True))
            p.setPen(QColor(150, 146, 142) if past else QColor(240, 237, 232, 235))
            p.drawText(QRectF(34, y + 2, w - 160, 20), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(ev.title, Qt.TextElideMode.ElideRight, int(w - 160)))
            span = fmt_span(ev)
            if self.mode == "week":
                span = f"{weekday_name(ev.start.date(), short=True)} {span}"
            if ev.id and ev.id == self.pending:
                p.setFont(font(8.5, bold=True))
                label = t("SİL?")
                bw = p.fontMetrics().horizontalAdvance(label) + 22
                rect = QRectF(w - bw, y + 3, bw, 18)
                p.fillRect(rect, a)
                p.setPen(QColor(12, 12, 14))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
                self._delete_rect = rect
            else:
                p.setFont(font(9.5, mono=True))
                p.setPen(a if ongoing else QColor(235, 232, 228, 200))
                p.drawText(QRectF(w - 124, y + 2, 124, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, span)
            if ev.location:
                p.setFont(font(9, mono=True))
                p.setPen(QColor(150, 146, 142))
                p.drawText(QRectF(34, y + 22, w - 44, 14), Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(ev.location, Qt.TextElideMode.ElideRight, int(w - 44)))
            if ongoing:
                frac = (now - ev.start).total_seconds() / max(1.0, (ev.end - ev.start).total_seconds())
                n, x0 = 32, 34.0
                seg = (w - x0) / n
                for k in range(n):
                    on = k < int(round(frac * n))
                    p.fillRect(QRectF(x0 + k * seg, y + 38, seg - 2, 3), QColor(a.red(), a.green(), a.blue(), 230 if on else 30))
            p.fillRect(QRectF(34, y + ROW_H - 2, w - 34, 1), QColor(255, 255, 255, 14))
        if more:
            p.setFont(font(8.5, bold=True))
            p.setPen(a)
            p.drawText(QRectF(0, LIST_TOP + len(rows) * ROW_H, w, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       t("+{n} ETKİNLİK DAHA", n=more))
