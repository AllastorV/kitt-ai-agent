from __future__ import annotations

import asyncio
import datetime
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPolygonF, QTextBlockFormat, QTextCharFormat,
    QTextCursor, QTextDocument, QTextFormat,
)
from PyQt6.QtWidgets import QPlainTextEdit, QPushButton, QTextEdit, QWidget

from kitt.core.i18n import t
from kitt.ui.hud_tools import _Panel, http_get

SEGMENTS = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc",
    "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg",
}
WMO = {
    0: "Açık", 1: "Az bulutlu", 2: "Parçalı bulutlu", 3: "Kapalı hava", 45: "Sisli", 48: "Sisli",
    51: "Çisenti", 53: "Çisenti", 55: "Çisenti", 61: "Yağmurlu", 63: "Yağmurlu", 65: "Sağanak",
    71: "Karlı", 73: "Karlı", 75: "Yoğun kar", 80: "Sağanak", 81: "Sağanak", 82: "Sağanak",
    95: "Fırtına", 96: "Fırtına", 99: "Fırtına",
}
PARTIAL_EXT = (".crdownload", ".part", ".partial", ".download", ".opdownload", ".!qb", ".tmp")
SEARCH_ROOTS = ("Downloads", "Desktop", "Documents", "Pictures", "Videos", "Music")
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def font(size: float, bold: bool = False, mono: bool = False) -> QFont:
    f = QFont("Consolas" if mono else "Bahnschrift", 1)
    f.setPointSizeF(size)
    f.setBold(bold)
    return f


def seven_segment(p: QPainter, x: float, y: float, w: float, h: float, ch: str, on: QColor, off: QColor) -> None:
    th = w * 0.16
    hh = h / 2
    pts = {
        "a": [(th, 0), (w - th, 0), (w - th * 1.6, th), (th * 1.6, th)],
        "d": [(th * 1.6, h - th), (w - th * 1.6, h - th), (w - th, h), (th, h)],
        "g": [(th * 1.2, hh), (th * 1.8, hh - th / 2), (w - th * 1.8, hh - th / 2), (w - th * 1.2, hh), (w - th * 1.8, hh + th / 2), (th * 1.8, hh + th / 2)],
        "f": [(0, th), (th, th * 1.6), (th, hh - th * 0.7), (0, hh - th * 0.2)],
        "e": [(0, hh + th * 0.2), (th, hh + th * 0.7), (th, h - th * 1.6), (0, h - th)],
        "b": [(w, th), (w, hh - th * 0.2), (w - th, hh - th * 0.7), (w - th, th * 1.6)],
        "c": [(w, hh + th * 0.2), (w, h - th), (w - th, h - th * 1.6), (w - th, hh + th * 0.7)],
    }
    lit = SEGMENTS.get(ch, "")
    p.setPen(Qt.PenStyle.NoPen)
    for name, poly in pts.items():
        p.setBrush(on if name in lit else off)
        p.drawPolygon(QPolygonF([QPointF(x + a, y + b) for a, b in poly]))


def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def parse_minutes(arg: str) -> tuple[float, str]:
    m = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(seconds?|secs?|saniye|sn|s|minutes?|mins?|dakika|dk|m|hours?|saat|sa|h)?\b", arg.lower()
    )
    if not m:
        raise ValueError(arg)
    value = float(m.group(1).replace(",", "."))
    unit = m.group(2) or "dk"
    if unit.startswith(("sec", "san", "sn")) or unit == "s":
        value /= 60.0
    elif unit.startswith(("hour", "saat", "sa")) or unit == "h":
        value *= 60.0
    label = (arg[: m.start()] + arg[m.end():]).strip(" |-:")
    return value, label


def parse_query(arg: str) -> tuple[list[str], set[str], float | None]:
    words, exts, days = [], set(), None
    for tok in arg.lower().split():
        if tok.startswith("ext:"):
            exts.update("." + e.strip(".") for e in tok[4:].split(",") if e.strip("."))
        elif tok.startswith("days:"):
            try:
                days = float(tok[5:])
            except ValueError:
                pass
        elif tok.startswith("."):
            exts.add(tok)
        elif tok:
            words.append(tok)
    return words, exts, days


def find_files(roots: list[Path], words: list[str], exts: set[str], days: float | None, now: float, limit: int = 30) -> list[tuple[float, Path, int]]:
    found = []
    budget = 60000
    for root in roots:
        stack = [(root, 0)]
        while stack and budget > 0:
            folder, depth = stack.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for e in entries:
                budget -= 1
                name = e.name.lower()
                if e.is_dir(follow_symlinks=False):
                    if depth < 4 and not name.startswith((".", "node_modules", "__pycache__", "$")):
                        stack.append((Path(e.path), depth + 1))
                    continue
                if exts and Path(name).suffix not in exts:
                    continue
                if any(w not in name for w in words):
                    continue
                try:
                    st = e.stat()
                except OSError:
                    continue
                if days is not None and now - st.st_mtime > days * 86400:
                    continue
                found.append((st.st_mtime, Path(e.path), st.st_size))
    found.sort(key=lambda r: r[0], reverse=True)
    return found[:limit]


def readable(line: str) -> str:
    line = ANSI.sub("", line).rstrip()
    if not line.startswith("{"):
        return line
    try:
        obj = json.loads(line)
    except ValueError:
        return line
    for key in ("result", "text", "content", "message", "delta"):
        value = obj.get(key) if isinstance(obj, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            inner = readable(json.dumps(value))
            if inner and not inner.startswith("{"):
                return inner
        if isinstance(value, list):
            texts = [v.get("text", "") for v in value if isinstance(v, dict) and v.get("text")]
            if texts:
                return " ".join(texts)
    kind = obj.get("type") if isinstance(obj, dict) else None
    return f"· {kind}" if kind else ""


class _Live(_Panel):
    live = True
    panel_width = 440


class TimerView(_Live):
    panel_height = 250
    _sig_done = pyqtSignal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.total = 0.0
        self.end = 0.0
        self.label = ""
        self.done_at: float | None = None
        self.on_done = None
        self._sig_done.connect(lambda label: self.on_done(label) if self.on_done else None)
        self._alarm = QTimer(self)
        self._alarm.setSingleShot(True)
        self._alarm.timeout.connect(self._check_done)

    def start(self, arg: str, clock=time.monotonic) -> None:
        minutes, label = parse_minutes(arg)
        self.total = max(1.0, minutes * 60.0)
        self.end = clock() + self.total
        self.label = label
        self.done_at = None
        self._note((label or t("ZAMANLAYICI")).upper())
        self._alarm.start(int(self.total * 1000) + 50)

    def stop(self) -> None:
        self.total = 0.0
        self.done_at = None
        self._alarm.stop()
        self._note(t("DURDU"))

    def _check_done(self) -> None:
        if not self.total or self.done_at is not None:
            return
        left = self.remaining()
        if left > 0.0:
            self._alarm.start(int(left * 1000) + 50)
            return
        self.done_at = time.monotonic()
        self._note(t("SÜRE DOLDU"))
        self._sig_done.emit(self.label)
        self.update()

    def remaining(self, clock=time.monotonic) -> float:
        return max(0.0, self.end - clock()) if self.total else 0.0

    def paintEvent(self, _ev) -> None:
        if self.total and self.done_at is None and self.remaining() <= 0.0:
            self._check_done()
        now = time.monotonic()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        a = self.accent
        left = int(round(self.remaining()))
        text = f"{left // 3600:02d}:{left // 60 % 60:02d}:{left % 60:02d}" if left >= 3600 else f"{left // 60:02d}:{left % 60:02d}"
        flash = self.done_at is not None and int((now - self.done_at) * 2.5) % 2 == 0
        on = QColor(a.red(), a.green(), a.blue(), 255 if not flash else 90)
        off = QColor(a.red(), a.green(), a.blue(), 22)
        dw, dh, gap = 46.0, 84.0, 12.0
        widths = [18.0 if ch == ":" else dw for ch in text]
        x = (self.width() - (sum(widths) + gap * (len(text) - 1))) / 2
        y = 18.0
        for ch, cw in zip(text, widths):
            if ch == ":":
                p.setBrush(on)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(x + cw / 2, y + dh * 0.32), 4.5, 4.5)
                p.drawEllipse(QPointF(x + cw / 2, y + dh * 0.68), 4.5, 4.5)
            else:
                seven_segment(p, x, y, cw, dh, ch, on, off)
            x += cw + gap
        frac = 1.0 - self.remaining() / self.total if self.total else 0.0
        bar = QRectF(10, y + dh + 26, self.width() - 20, 6)
        p.fillRect(bar, QColor(255, 255, 255, 18))
        p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * frac, bar.height()), a)
        p.end()


def fetch_weather(place: str) -> dict:
    geo = json.loads(http_get("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({"name": place, "count": 1})))
    hit = geo["results"][0]
    q = urllib.parse.urlencode({
        "latitude": hit["latitude"], "longitude": hit["longitude"], "timezone": "auto", "forecast_days": 2,
        "hourly": "temperature_2m,precipitation_probability",
        "current": "temperature_2m,weather_code,wind_speed_10m,relative_humidity_2m",
    })
    data = json.loads(http_get("https://api.open-meteo.com/v1/forecast?" + q))
    data["name"] = hit.get("name", place)
    return data


def weather_summary(data: dict) -> str:
    cur = data["current"]
    hourly = data["hourly"]
    start = next((i for i, v in enumerate(hourly["time"]) if v[:13] >= cur["time"][:13]), 0)
    temps = [v for v in hourly["temperature_2m"][start:start + 24] if v is not None]
    rain = [v for v in hourly["precipitation_probability"][start:start + 24] if v is not None]
    return t(
        "{name}: şu an {temp}°, {cond}, rüzgâr {wind} km/s, nem %{hum}. Önümüzdeki 24 saatte en düşük {lo}°, en yüksek {hi}°, yağış ihtimali en çok %{rain}.",
        name=data["name"], temp=round(cur["temperature_2m"]), cond=t(WMO.get(int(cur["weather_code"]), "—")).lower(),
        wind=round(cur["wind_speed_10m"]), hum=round(cur["relative_humidity_2m"]),
        lo=round(min(temps)) if temps else "—", hi=round(max(temps)) if temps else "—", rain=max(rain) if rain else 0,
    )


class WeatherView(_Panel):
    panel_height = 330
    _sig = pyqtSignal(object)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.data: dict | None = None
        self.place = ""
        self._sig.connect(self._apply)

    def load(self, place: str) -> None:
        self.place = place.strip()
        self._note(t("YÜKLENİYOR") + f" · {self.place.upper()}")
        threading.Thread(target=self._fetch, args=(self.place,), daemon=True).start()

    def _fetch(self, place: str) -> None:
        try:
            self._sig.emit(fetch_weather(place))
        except Exception:
            self._sig.emit(None)

    def _apply(self, data) -> None:
        self.data = data
        if data is None:
            self._note(t("HAVA DURUMU ALINAMADI"))
        else:
            self._note(f"{data['name'].upper()} · OPEN-METEO")
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(6, 6, 8, 200))
        a = self.accent
        if not self.data:
            p.end()
            return
        cur = self.data["current"]
        hourly = self.data["hourly"]
        now = cur["time"][:13]
        start = next((i for i, v in enumerate(hourly["time"]) if v[:13] >= now), 0)
        temps = hourly["temperature_2m"][start:start + 24]
        rain = hourly["precipitation_probability"][start:start + 24]
        hours = hourly["time"][start:start + 24]
        p.setPen(QColor(240, 236, 232))
        p.setFont(font(34, bold=True))
        p.drawText(QRectF(14, 6, 200, 56), Qt.AlignmentFlag.AlignVCenter, f"{cur['temperature_2m']:.0f}°")
        p.setFont(font(10, bold=True))
        p.setPen(a)
        p.drawText(QRectF(150, 12, 400, 20), Qt.AlignmentFlag.AlignVCenter, t(WMO.get(int(cur["weather_code"]), "—")).upper())
        p.setPen(QColor(190, 186, 182))
        p.setFont(font(9))
        p.drawText(
            QRectF(150, 34, 420, 20), Qt.AlignmentFlag.AlignVCenter,
            t("RÜZGÂR {w} KM/S · NEM %{h}", w=f"{cur['wind_speed_10m']:.0f}", h=f"{cur['relative_humidity_2m']:.0f}"),
        )
        if len(temps) < 2:
            p.end()
            return
        chart = QRectF(14, 84, self.width() - 28, self.height() - 120)
        lo, hi = min(temps) - 1, max(temps) + 1
        step = chart.width() / (len(temps) - 1)
        for i, r in enumerate(rain):
            if r:
                bh = chart.height() * r / 100.0 * 0.6
                p.fillRect(QRectF(chart.left() + i * step - 3, chart.bottom() - bh, 6, bh), QColor(90, 150, 255, 90))
        path = QPainterPath()
        pts = [QPointF(chart.left() + i * step, chart.bottom() - (v - lo) / (hi - lo) * chart.height()) for i, v in enumerate(temps)]
        path.moveTo(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        p.setPen(QPen(a, 2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.setFont(font(8))
        for i in range(0, len(pts), 3):
            p.setPen(QColor(236, 232, 228))
            p.drawText(QRectF(pts[i].x() - 20, pts[i].y() - 20, 40, 14), Qt.AlignmentFlag.AlignCenter, f"{temps[i]:.0f}°")
            p.setPen(QColor(150, 146, 142))
            p.drawText(QRectF(pts[i].x() - 20, chart.bottom() + 6, 40, 14), Qt.AlignmentFlag.AlignCenter, hours[i][11:16])
        p.end()


def net_totals() -> tuple[int, int] | None:
    out = subprocess.run(["netstat", "-e"], capture_output=True, text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    for line in out.splitlines():
        nums = re.findall(r"\d+", line)
        if len(nums) >= 2 and all(len(n) >= 4 for n in nums[-2:]):
            return int(nums[-2]), int(nums[-1])
    return None


class NetView(_Live):
    panel_height = 400
    panel_width = 620

    def __init__(self, parent: QWidget, downloads: Path | None = None) -> None:
        super().__init__(parent)
        self.down: list[float] = []
        self.up: list[float] = []
        self.files: list[tuple[str, int, float]] = []
        self.downloads = downloads or Path.home() / "Downloads"
        self._sizes: dict[str, tuple[int, float]] = {}
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self.destroyed.connect(lambda *_: self._stop.set())

    def _run(self) -> None:
        prev = None
        while not self._stop.is_set():
            try:
                if self.isVisible():
                    cur = net_totals()
                    now = time.monotonic()
                    if cur and prev:
                        dt = max(0.1, now - prev[2])
                        self.down = (self.down + [max(0, cur[0] - prev[0]) / dt])[-90:]
                        self.up = (self.up + [max(0, cur[1] - prev[1]) / dt])[-90:]
                    if cur:
                        prev = (cur[0], cur[1], now)
                    self.files = self.scan(now)
            except Exception:
                pass
            self._stop.wait(1.0)

    def scan(self, now: float) -> list[tuple[str, int, float]]:
        rows = []
        try:
            entries = list(os.scandir(self.downloads))
        except OSError:
            return rows
        for e in entries:
            if not e.is_file() or not e.name.lower().endswith(PARTIAL_EXT):
                continue
            try:
                size = e.stat().st_size
            except OSError:
                continue
            last = self._sizes.get(e.path)
            speed = (size - last[0]) / max(0.1, now - last[1]) if last else 0.0
            self._sizes[e.path] = (size, now)
            rows.append((e.name, size, max(0.0, speed)))
        return sorted(rows, key=lambda r: -r[2])[:4]

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(6, 6, 8, 200))
        a = self.accent
        d = self.down[-1] if self.down else 0.0
        u = self.up[-1] if self.up else 0.0
        p.setFont(font(10, bold=True))
        p.setPen(a)
        p.drawText(QRectF(12, 4, 280, 20), Qt.AlignmentFlag.AlignVCenter, f"▼ {fmt_size(d)}/s")
        p.setPen(QColor(190, 186, 182))
        p.drawText(QRectF(200, 4, 280, 20), Qt.AlignmentFlag.AlignVCenter, f"▲ {fmt_size(u)}/s")
        chart = QRectF(12, 30, self.width() - 24, 150)
        p.setPen(QPen(QColor(255, 255, 255, 18), 1))
        for k in range(1, 4):
            y = chart.top() + chart.height() * k / 4
            p.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))
        top = max([1024.0, *self.down, *self.up])
        for series, col in ((self.up, QColor(200, 196, 192, 170)), (self.down, a)):
            if len(series) < 2:
                continue
            step = chart.width() / 89
            off = chart.width() - step * (len(series) - 1)
            path = QPainterPath()
            for i, v in enumerate(series):
                pt = QPointF(chart.left() + off + i * step, chart.bottom() - v / top * chart.height())
                path.lineTo(pt) if i else path.moveTo(pt)
            p.setPen(QPen(col, 1.8))
            p.drawPath(path)
        y = chart.bottom() + 14
        p.setFont(font(9, bold=True))
        p.setPen(a)
        p.drawText(QRectF(12, y, 400, 16), Qt.AlignmentFlag.AlignVCenter, t("AKTİF İNDİRMELER"))
        p.setFont(font(9, mono=True))
        if not self.files:
            p.setPen(QColor(150, 146, 142))
            p.drawText(QRectF(12, y + 20, 500, 16), Qt.AlignmentFlag.AlignVCenter, t("İndirme yok."))
        for i, (name, size, speed) in enumerate(self.files):
            p.setPen(QColor(225, 221, 217))
            row = QRectF(12, y + 20 + i * 20, self.width() - 24, 16)
            p.drawText(row, Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, int(row.width() - 190)))
            p.setPen(QColor(170, 166, 162))
            p.drawText(row, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{fmt_size(size)} · {fmt_size(speed)}/s")
        p.end()


class TerminalView(_Panel):
    live = True
    panel_height = 480
    panel_width = 620

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setFont(font(9, mono=True))
        self.text.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        self.text.setMaximumBlockCount(2000)
        self.tasks = lambda: []
        self._key = ("", 0)
        self.restyle(self.accent)

    def restyle(self, accent: QColor) -> None:
        super().restyle(accent)
        a = self.accent
        self.text.setStyleSheet(
            "QPlainTextEdit{background:rgba(6,6,8,230);color:#c9c6c2;border:none;}"
            "QScrollBar{background:transparent;width:6px;}"
            f"QScrollBar::handle{{background:rgba({a.red()},{a.green()},{a.blue()},140);}}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0;}"
        )

    def resizeEvent(self, ev) -> None:
        self.text.setGeometry(self.rect())
        super().resizeEvent(ev)

    def pick(self):
        tasks = list(self.tasks())
        running = [r for r in tasks if r.status == "running"]
        return running[-1] if running else (tasks[-1] if tasks else None)

    def refresh(self) -> None:
        rec = self.pick()
        if rec is None:
            if self._key != ("", -1):
                self._key = ("", -1)
                self._note(t("ÇALIŞAN GÖREV YOK"))
                self.text.setPlainText("")
            return
        raw = getattr(rec, "live", "") or rec.output or rec.last_line
        key = (rec.task_id, len(raw), rec.status, raw[-256:])
        if key == self._key:
            return
        self._key = key
        self._note(f"{rec.agent.upper()} · {Path(rec.project_path).name} · {rec.status.upper()}")
        lines = [readable(ln) for ln in raw.splitlines()]
        bar = self.text.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4
        self.text.setPlainText("\n".join(ln for ln in lines if ln))
        if at_end:
            bar.setValue(bar.maximum())

    def paintEvent(self, ev) -> None:
        self.refresh()
        super().paintEvent(ev)


class FilesView(_Panel):
    panel_height = 500
    panel_width = 620
    _sig = pyqtSignal(object)
    ROW = 46

    def __init__(self, parent: QWidget, roots: list[Path] | None = None, opener=os.startfile) -> None:
        super().__init__(parent)
        self.roots = roots or [Path.home() / r for r in SEARCH_ROOTS]
        self.opener = opener
        self.rows: list[tuple[float, Path, int]] = []
        self.thumbs: dict[str, QImage] = {}
        self.offset = 0
        self._sig.connect(self._apply)
        self.setMouseTracking(True)
        self._hover = -1

    def search(self, query: str) -> None:
        self._note(t("ARANIYOR") + f" · {query.upper()}")
        self.rows, self.offset = [], 0
        threading.Thread(target=self._run, args=(query,), daemon=True).start()

    def _run(self, query: str) -> None:
        words, exts, days = parse_query(query)
        rows = find_files(self.roots, words, exts, days, time.time())
        thumbs = {}
        for _, path, _ in rows[:20]:
            if path.suffix.lower() in IMAGE_EXT:
                img = QImage(str(path))
                if not img.isNull():
                    thumbs[str(path)] = img.scaled(36, 36, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        self._sig.emit((query, rows, thumbs))

    def _apply(self, result) -> None:
        query, self.rows, self.thumbs = result
        self._note(t("{n} SONUÇ", n=len(self.rows)) + f" · {query.upper()}")
        self.update()

    def row_at(self, y: float) -> int:
        i = int(y // self.ROW) + self.offset
        return i if 0 <= i < len(self.rows) else -1

    def mouseMoveEvent(self, ev) -> None:
        self._hover = self.row_at(ev.position().y())
        self.update()

    def mousePressEvent(self, ev) -> None:
        i = self.row_at(ev.position().y())
        if i >= 0 and ev.button() == Qt.MouseButton.LeftButton:
            try:
                self.opener(str(self.rows[i][1]))
            except OSError:
                self._note(t("AÇILAMADI: {name}", name=self.rows[i][1].name.upper()))

    def wheelEvent(self, ev) -> None:
        visible = max(1, self.height() // self.ROW)
        self.offset = min(max(0, self.offset - (1 if ev.angleDelta().y() > 0 else -1)), max(0, len(self.rows) - visible))
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(6, 6, 8, 200))
        a = self.accent
        for k, (mtime, path, size) in enumerate(self.rows[self.offset:]):
            y = k * self.ROW
            if y > self.height():
                break
            i = k + self.offset
            if i == self._hover:
                p.fillRect(QRectF(0, y, self.width(), self.ROW - 2), QColor(a.red(), a.green(), a.blue(), 34))
            thumb = self.thumbs.get(str(path))
            box = QRectF(8, y + 5, 36, 36)
            if thumb is not None:
                p.drawImage(box, thumb, QRectF(0, 0, 36, 36))
            else:
                p.setPen(QPen(a, 1.2))
                p.setBrush(QColor(20, 20, 24))
                p.drawRoundedRect(box, 4, 4)
                p.setFont(font(7.5, bold=True))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, (path.suffix[1:5] or "?").upper())
            p.setPen(QColor(236, 232, 228))
            p.setFont(font(9.5, bold=True))
            name_rect = QRectF(54, y + 4, self.width() - 64, 18)
            p.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(path.name, Qt.TextElideMode.ElideMiddle, int(name_rect.width())))
            p.setPen(QColor(150, 146, 142))
            p.setFont(font(8))
            when = datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
            info = f"{when} · {fmt_size(size)} · {path.parent}"
            p.drawText(QRectF(54, y + 22, self.width() - 64, 16), Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(info, Qt.TextElideMode.ElideMiddle, int(self.width() - 64)))
        if not self.rows:
            p.setPen(QColor(150, 146, 142))
            p.setFont(font(9))
            p.drawText(QRectF(10, 10, self.width() - 20, 20), Qt.AlignmentFlag.AlignVCenter, t("Sonuç yok."))
        p.end()


def notes_file(vault: str) -> Path:
    base = Path(vault) if vault and Path(vault).is_dir() else Path.home() / "Documents"
    return base / "K.I.T.T. Notes.md"


def find_note(vault: str, name: str) -> Path | None:
    if not vault or not Path(vault).is_dir():
        return None
    want = name.strip().lower().removesuffix(".md")
    best = None
    for path in Path(vault).rglob("*.md"):
        if any(part.startswith(".") for part in path.parts):
            continue
        stem = path.stem.lower()
        if stem == want:
            return path
        if want and want in stem and (best is None or len(stem) < len(best.stem)):
            best = path
    return best


def append_note(vault: str, text: str, now: datetime.datetime | None = None) -> Path:
    path = notes_file(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.datetime.now()).strftime("%Y-%m-%d %H:%M")
    head = "" if path.exists() else "# K.I.T.T. Notes\n\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"{head}- {stamp} · {text.strip()}\n")
    return path


NOTE_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?\s*[·\-–]\s*")
HEADING_PT = {1: 15.0, 2: 12.5, 3: 11.0}


def _span(doc: QTextDocument, start: int, end: int, fmt: QTextCharFormat) -> None:
    cur = QTextCursor(doc)
    cur.setPosition(start)
    cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    cur.mergeCharFormat(fmt)


def style_markdown(doc: QTextDocument, accent: QColor) -> None:
    a = QColor(accent)
    doc.setDocumentMargin(22)
    edit = QTextCursor(doc)
    edit.beginEditBlock()
    block = doc.begin()
    first = True
    while block.isValid():
        bf = block.blockFormat()
        level = bf.headingLevel()
        start, end = block.position(), block.position() + block.length() - 1
        fmt = QTextBlockFormat(bf)
        fmt.setLineHeight(145.0, 1)
        if level:
            fmt.setTopMargin(0 if first else 18)
            fmt.setBottomMargin(8)
            fmt.setProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth, 1)
            ch = QTextCharFormat()
            ch.setForeground(a)
            ch.setFontFamilies(["Bahnschrift"])
            ch.setFontPointSize(HEADING_PT.get(level, 10.5))
            ch.setFontWeight(QFont.Weight.DemiBold)
            ch.setFontCapitalization(QFont.Capitalization.AllUppercase)
            ch.setFontLetterSpacing(112.0)
            _span(doc, start, end, ch)
        else:
            fmt.setBottomMargin(5)
            if bf.property(QTextFormat.Property.BlockQuoteLevel):
                fmt.setBackground(QColor(a.red(), a.green(), a.blue(), 26))
                fmt.setLeftMargin(37)
                ch = QTextCharFormat()
                ch.setForeground(QColor(214, 210, 206))
                ch.setFontItalic(True)
                _span(doc, start, end, ch)
            if bf.marker() == QTextBlockFormat.MarkerType.Checked:
                ch = QTextCharFormat()
                ch.setForeground(QColor(130, 126, 122))
                ch.setFontStrikeOut(True)
                _span(doc, start, end, ch)
            stamp = NOTE_STAMP.match(block.text())
            if stamp:
                ch = QTextCharFormat()
                ch.setForeground(a.lighter(125))
                ch.setFontFamilies(["Consolas"])
                ch.setFontPointSize(9.0)
                _span(doc, start, start + stamp.end(), ch)
        cur = QTextCursor(block)
        cur.setBlockFormat(fmt)
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            cf = frag.charFormat()
            ch = QTextCharFormat()
            if cf.isAnchor():
                ch.setForeground(a)
                ch.setFontUnderline(True)
            elif cf.fontFixedPitch() or "monospace" in [x.lower() for x in (cf.fontFamilies() or [])]:
                ch.setBackground(QColor(255, 255, 255, 16))
                ch.setForeground(QColor(255, 214, 200))
                ch.setFontFamilies(["Consolas"])
            elif cf.fontWeight() >= QFont.Weight.Bold and not level:
                ch.setForeground(QColor(255, 255, 255))
            else:
                ch = None
            if ch is not None:
                _span(doc, frag.position(), frag.position() + frag.length(), ch)
            it += 1
        first = False
        block = block.next()
    edit.endEditBlock()


class NoteView(_Panel):
    panel_height = 500
    panel_width = 620

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.vault = ""
        self._body = ""
        self.text = QTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setFrameShape(QTextEdit.Shape.NoFrame)
        self.text.setFont(font(10))
        self.restyle(self.accent)

    def restyle(self, accent: QColor) -> None:
        super().restyle(accent)
        a = self.accent
        if getattr(self, "_body", ""):
            self._render()
        self.text.setStyleSheet(
            f"QTextEdit{{background:rgba(6,6,8,230);color:#d6d2ce;border:none;"
            f"selection-background-color:rgba({a.red()},{a.green()},{a.blue()},110);}}"
            "QScrollBar{background:transparent;width:6px;}"
            f"QScrollBar::handle{{background:rgba({a.red()},{a.green()},{a.blue()},140);}}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0;}"
        )

    def resizeEvent(self, ev) -> None:
        self.text.setGeometry(self.rect())
        super().resizeEvent(ev)

    def _render(self) -> None:
        name = getattr(self, "persona", "K.I.T.T.")
        self.text.setMarkdown(re.sub(r"^# K\.I\.T\.T\. Notes", f"# {name} Notes", self._body, flags=re.M))
        style_markdown(self.text.document(), self.accent)

    def show_file(self, path: Path) -> None:
        try:
            body = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            self._note(t("NOT OKUNAMADI"))
            return
        if body.startswith("---"):
            end = body.find("\n---", 3)
            if end > 0:
                body = body[end + 4:]
        body = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", body)
        body = re.sub(r"\[\[([^\]]+)\]\]", r"\1", body)
        self._body = body
        self._render()
        self._note(path.stem.upper())

    def show_note(self, name: str) -> None:
        path = find_note(self.vault, name) if name else notes_file(self.vault)
        if path is None or not path.exists():
            self._note(t("NOT BULUNAMADI: {name}", name=name.upper()))
            self._body = ""
            self.text.setPlainText("")
            return
        self.show_file(path)

    def add(self, text: str) -> None:
        self.show_file(append_note(self.vault, text))


class MediaView(_Live):
    panel_height = 260
    _sig = pyqtSignal(object)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.info: dict | None = None
        self.cover: QImage | None = None
        self._cover_key = ""
        self._cmd: str | None = None
        self._stop = threading.Event()
        self._sig.connect(self._apply)
        self._buttons = []
        for i, (label, cmd) in enumerate((("◁◁", "prev"), ("▷ ‖", "toggle"), ("▷▷", "next"))):
            b = QPushButton(label, self)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, c=cmd: self.command(c))
            self._buttons.append(b)
        self.restyle(self.accent)
        threading.Thread(target=self._run, daemon=True).start()
        self.destroyed.connect(lambda *_: self._stop.set())

    def restyle(self, accent: QColor) -> None:
        super().restyle(accent)
        a = self.accent
        for b in getattr(self, "_buttons", []):
            b.setStyleSheet(
                f"QPushButton{{background:rgba(10,10,12,200);color:rgb({a.red()},{a.green()},{a.blue()});"
                f"border:1px solid rgba({a.red()},{a.green()},{a.blue()},120);font-size:14px;}}"
                f"QPushButton:hover{{background:rgba({a.red()},{a.green()},{a.blue()},50);}}"
            )

    def resizeEvent(self, ev) -> None:
        for i, b in enumerate(self._buttons):
            b.setGeometry(150 + i * 46, self.height() - 40, 40, 30)
        super().resizeEvent(ev)

    def command(self, cmd: str) -> None:
        self._cmd = cmd

    def _run(self) -> None:
        try:
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
            from winrt.windows.storage.streams import Buffer, InputStreamOptions
        except Exception:
            self._sig.emit({"error": t("Medya bilgisi için winrt paketleri gerekli.")})
            return

        async def loop() -> None:
            mgr = await Manager.request_async()
            while not self._stop.is_set():
                if not self.isVisible():
                    await asyncio.sleep(1.0)
                    continue
                s = mgr.get_current_session()
                if s is None:
                    self._sig.emit({"error": t("Şu an çalan bir şey yok.")})
                    await asyncio.sleep(1.5)
                    continue
                cmd, self._cmd = self._cmd, None
                if cmd == "toggle":
                    await s.try_toggle_play_pause_async()
                elif cmd == "next":
                    await s.try_skip_next_async()
                elif cmd == "prev":
                    await s.try_skip_previous_async()
                props = await s.try_get_media_properties_async()
                tl = s.get_timeline_properties()
                playing = int(s.get_playback_info().playback_status) == 4
                info = {
                    "title": props.title or "", "artist": props.artist or "", "app": s.source_app_user_model_id or "",
                    "pos": tl.position.total_seconds(), "end": tl.end_time.total_seconds(), "playing": playing,
                    "stamp": time.monotonic(),
                }
                key = f"{info['title']}|{info['artist']}"
                if key != self._cover_key and props.thumbnail is not None:
                    try:
                        stream = await props.thumbnail.open_read_async()
                        buf = Buffer(stream.size)
                        await stream.read_async(buf, buf.capacity, InputStreamOptions.READ_AHEAD)
                        info["cover"] = bytes(memoryview(buf))
                    except Exception:
                        info["cover"] = b""
                    self._cover_key = key
                self._sig.emit(info)
                await asyncio.sleep(0.25 if cmd else 1.0)

        try:
            asyncio.run(loop())
        except Exception:
            self._sig.emit({"error": t("Medya bilgisi okunamadı.")})

    def _apply(self, info: dict) -> None:
        self.info = info
        if "cover" in info:
            img = QImage.fromData(info["cover"]) if info["cover"] else QImage()
            self.cover = None if img.isNull() else img
        self._note(info.get("app", "").split("!")[0].split(".")[-1].upper() or t("MEDYA"))
        self.update()

    def position(self) -> tuple[float, float]:
        if not self.info or "end" not in self.info:
            return 0.0, 0.0
        pos = self.info["pos"] + (time.monotonic() - self.info["stamp"] if self.info["playing"] else 0.0)
        return min(pos, self.info["end"]), self.info["end"]

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(6, 6, 8, 200))
        a = self.accent
        box = QRectF(8, 8, 128, 128)
        if self.cover is not None:
            p.drawImage(box, self.cover, QRectF(self.cover.rect()))
        else:
            p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 120), 1))
            p.setBrush(QColor(16, 16, 20))
            p.drawRect(box)
            p.setFont(font(26))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, "♪")
        info = self.info or {}
        if "error" in info:
            p.setPen(QColor(170, 166, 162))
            p.setFont(font(10))
            p.drawText(QRectF(150, 10, self.width() - 160, 40), Qt.TextFlag.TextWordWrap, info["error"])
            p.end()
            return
        p.setPen(QColor(240, 236, 232))
        p.setFont(font(12, bold=True))
        tr = QRectF(150, 8, self.width() - 160, 24)
        p.drawText(tr, Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(info.get("title", ""), Qt.TextElideMode.ElideRight, int(tr.width())))
        p.setPen(QColor(180, 176, 172))
        p.setFont(font(10))
        p.drawText(QRectF(150, 34, self.width() - 160, 20), Qt.AlignmentFlag.AlignVCenter, info.get("artist", ""))
        pos, end = self.position()
        bar = QRectF(150, 92, self.width() - 160, 4)
        p.fillRect(bar, QColor(255, 255, 255, 24))
        if end > 0:
            p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * pos / end, bar.height()), a)
        p.setFont(font(8.5, mono=True))
        p.setPen(QColor(160, 156, 152))
        fmt = lambda s: f"{int(s) // 60}:{int(s) % 60:02d}"
        p.drawText(QRectF(150, 100, 80, 16), Qt.AlignmentFlag.AlignLeft, fmt(pos))
        p.drawText(QRectF(bar.right() - 80, 100, 80, 16), Qt.AlignmentFlag.AlignRight, fmt(end))
        p.end()
