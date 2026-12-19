from __future__ import annotations

import ctypes
import math
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QEasingCurve, QObject, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QPlainTextEdit, QWidget

from kitt.ui.hud_calendar import CalendarView
from kitt.ui.hud_integrations import IntegrationsView
from kitt.ui.hud_more import FilesView, MediaView, NetView, NoteView, TerminalView, TimerView, WeatherView
from kitt.ui.hud_tools import DiffView, ImageView, MapView
from kitt.core.i18n import language, t

KINDS = ("tasks", "system", "result", "map", "image", "diff", "terminal", "media", "timer", "weather", "files", "note", "network", "calendar", "integrations")
TITLES = {"tasks": "GÖREVLER", "system": "SİSTEM", "result": "SONUÇ", "map": "HARİTA", "image": "GÖRÜNTÜ", "diff": "KOD FARKI",
    "terminal": "AJAN TERMİNALİ", "media": "MEDYA", "timer": "ZAMANLAYICI", "weather": "HAVA DURUMU",
    "files": "DOSYALAR", "note": "NOTLAR", "network": "AĞ", "calendar": "TAKVİM", "integrations": "SERVİSLER"}
TOOLS = {
    "map": MapView, "image": ImageView, "diff": DiffView, "terminal": TerminalView, "media": MediaView,
    "timer": TimerView, "weather": WeatherView, "files": FilesView, "note": NoteView, "network": NetView,
    "calendar": CalendarView, "integrations": IntegrationsView,
}
STATUS_TEXT = {"queued": "SIRADA", "running": "ÇALIŞIYOR", "done": "TAMAM", "error": "HATA", "cancelled": "İPTAL"}
KITT_ACCENT = QColor(255, 38, 38)
KARR_ACCENT = QColor(255, 196, 26)
W = 440
HEADER = 40
OPEN_S = 0.38
CLOSE_S = 0.18
SIZES = {"kucuk": 360, "orta": 440, "buyuk": 580}
POSITIONS = ("sag_ust", "sag_alt", "sol_ust", "sol_alt", "orta", "ust_orta", "alt_orta")
LAYOUTS = ("sag", "sol", "ust", "alt", "orta")
ALIASES = {"gorevler": "tasks", "gorev": "tasks", "sistem": "system", "sonuc": "result", "harita": "map", "resim": "image", "goruntu": "image", "fark": "diff", "kod": "diff",
    "terminal": "terminal", "ajan": "terminal", "medya": "media", "muzik": "media", "music": "media", "zamanlayici": "timer",
    "sayac": "timer", "hava": "weather", "dosyalar": "files", "dosya": "files", "notlar": "note", "not": "note",
    "notes": "note", "ag": "network", "net": "network", "indirmeler": "network", "downloads": "network",
    "takvim": "calendar", "ajanda": "calendar", "calendar": "calendar", "agenda": "calendar", "randevular": "calendar",
    "servisler": "integrations", "services": "integrations", "entegrasyonlar": "integrations",
    "integrations": "integrations", "github": "integrations", "gmail": "integrations", "mail": "integrations"}
GAP = 16
MARGIN = 24


EN_WORDS = {
    "top_right": "sag_ust", "bottom_right": "sag_alt", "top_left": "sol_ust", "bottom_left": "sol_alt",
    "top_center": "ust_orta", "bottom_center": "alt_orta", "left_half": "sol_yari", "right_half": "sag_yari",
    "top_half": "ust_yari", "bottom_half": "alt_yari", "right": "sag", "left": "sol", "top": "ust",
    "bottom": "alt", "center": "orta", "middle": "orta", "small": "kucuk", "medium": "orta", "large": "buyuk",
    "square": "kare",
}
_EN_RE = re.compile(r"(?<![a-z])(" + "|".join(sorted(EN_WORDS, key=len, reverse=True)) + r")(?![a-z])")


def norm(text: str) -> str:
    t = text.strip().lower().translate(str.maketrans("çğıöşüâî", "cgiosuai"))
    return _EN_RE.sub(lambda m: EN_WORDS[m.group(1)], re.sub(r"[\s\-]+", "_", t))


def parse_target(arg: str, options) -> tuple[str, str]:
    words = norm(arg).split("_")
    head = ALIASES.get(words[0], words[0])
    tail = "_".join(words[1:])
    if head not in KINDS or tail not in options:
        raise ValueError(arg)
    return head, tail


def layout_positions(preset: str, sizes: dict[str, tuple[int, int]], area: QRect) -> dict[str, QPoint]:
    kinds = [k for k in KINDS if k in sizes]
    out: dict[str, QPoint] = {}
    if preset in ("sag", "sol"):
        y = area.top() + MARGIN
        for k in kinds:
            w, h = sizes[k]
            x = area.right() - w - MARGIN if preset == "sag" else area.left() + MARGIN
            out[k] = QPoint(x, y)
            y += h + GAP
        return out
    total = sum(sizes[k][0] for k in kinds) + GAP * max(0, len(kinds) - 1)
    x = area.left() + (area.width() - total) // 2 if preset in ("orta", "ust", "alt") else area.left() + MARGIN
    for k in kinds:
        w, h = sizes[k]
        if preset == "ust":
            y = area.top() + MARGIN
        elif preset == "alt":
            y = area.bottom() - h - MARGIN
        else:
            y = area.top() + (area.height() - h) // 2
        out[k] = QPoint(x, y)
        x += w + GAP
    return out


def corner_position(where: str, size: tuple[int, int], area: QRect) -> QPoint:
    w, h = size
    left, right = area.left() + MARGIN, area.right() - w - MARGIN
    top, bottom = area.top() + MARGIN, area.bottom() - h - MARGIN
    cx, cy = area.left() + (area.width() - w) // 2, area.top() + (area.height() - h) // 2
    return {
        "sag_ust": QPoint(right, top), "sag_alt": QPoint(right, bottom),
        "sol_ust": QPoint(left, top), "sol_alt": QPoint(left, bottom),
        "orta": QPoint(cx, cy), "ust_orta": QPoint(cx, top), "alt_orta": QPoint(cx, bottom),
    }[where]


def fmt_elapsed(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600:d}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def lit_segments(fraction: float | None, total: int) -> int:
    if fraction is None:
        return 0
    return int(round(min(max(fraction, 0.0), 1.0) * total))


class _MemStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def pct(value: float) -> str:
    return f"%{value:.0f}" if language() == "tr" else f"{value:.0f}%"


def system_summary() -> str:
    sampler = SystemSampler()
    sampler.sample()
    time.sleep(0.4)
    sampler.sample()
    s = sampler.stats
    return t("Sistem: işlemci {cpu}, bellek {ram}, ekran kartı {gpu}, görüntü belleği {vram}.",
             cpu=s["CPU"][1], ram=s["RAM"][1], gpu=s["GPU"][1], vram=s["VRAM"][1])


class SystemSampler:
    def __init__(self, interval: float = 1.5) -> None:
        self.stats: dict[str, tuple[float | None, str]] = {
            "CPU": (None, "—"), "RAM": (None, "—"), "GPU": (None, "—"), "VRAM": (None, "—"),
        }
        self._interval = interval
        self._stop = threading.Event()
        self._prev: tuple[int, int] | None = None
        self._thread: threading.Thread | None = None
        self._smi = shutil.which("nvidia-smi")

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="kitt-hud-sys", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.sample()
            except Exception:
                pass
            self._stop.wait(self._interval)

    def sample(self) -> None:
        idle, kern, user = (ctypes.c_ulonglong() for _ in range(3))
        if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            busy_total = (kern.value + user.value, idle.value)
            if self._prev is not None:
                total = busy_total[0] - self._prev[0]
                idle_d = busy_total[1] - self._prev[1]
                if total > 0:
                    cpu = 1.0 - idle_d / total
                    self.stats["CPU"] = (cpu, pct(cpu * 100))
            self._prev = busy_total
        mem = _MemStatus()
        mem.dwLength = ctypes.sizeof(_MemStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            used = (mem.ullTotalPhys - mem.ullAvailPhys) / 2**30
            total = mem.ullTotalPhys / 2**30
            self.stats["RAM"] = (used / total, f"{used:.1f}/{total:.0f} GB")
        if self._smi:
            out = subprocess.run(
                [self._smi, "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout.strip().splitlines()
            if out:
                gpu, used, total = (float(v) for v in out[0].split(","))
                self.stats["GPU"] = (gpu / 100.0, pct(gpu))
                self.stats["VRAM"] = (used / total if total else None, f"{used / 1024:.1f}/{total / 1024:.0f} GB")


def _font(size: float, bold: bool = False, mono: bool = False) -> QFont:
    f = QFont("Consolas" if mono else "Bahnschrift", 1)
    f.setPointSizeF(size)
    f.setBold(bold)
    if not mono:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
    return f


class HudPanel(QWidget):
    def __init__(self, kind: str, manager: "HudManager") -> None:
        super().__init__(None)
        self.kind = kind
        self._m = manager
        self._t0 = time.monotonic()
        self._drag: QPointF | None = None
        self._w = W
        self._born = time.monotonic()
        self._closing: float | None = None
        self._anim: QPropertyAnimation | None = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle(f"{manager.name} {t(TITLES[kind])}")
        self._text: QPlainTextEdit | None = None
        if kind == "result":
            self._text = QPlainTextEdit(self)
            self._text.setReadOnly(True)
            self._text.setFont(_font(9.5, mono=True))
            self._text.setFrameShape(QPlainTextEdit.Shape.NoFrame)
            self._text.setGeometry(22, HEADER + 44, self._w - 44, 380 - HEADER - 60)
        self.tool = TOOLS[kind](self) if kind in TOOLS else None
        self._body = self._text or self.tool
        if kind in TOOLS:
            self._w = getattr(self.tool, "panel_width", 620)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)
        self._tick()

    def showEvent(self, ev) -> None:
        self._born = time.monotonic()
        self._closing = None
        self.setWindowOpacity(0.0)
        if not self._timer.isActive():
            self._timer.start(50)
        super().showEvent(ev)

    def hideEvent(self, ev) -> None:
        self._timer.stop()
        if self.kind == "system":
            self._m.sampler.stop()
        super().hideEvent(ev)

    def reveal(self) -> float:
        r = min(max((time.monotonic() - self._born) / OPEN_S, 0.0), 1.0)
        return 1.0 - (1.0 - r) ** 3

    def close_animated(self) -> None:
        if self.isVisible() and self._closing is None:
            self._closing = time.monotonic()

    def glide(self, pos: QPoint, width: int | None = None) -> None:
        if width is not None and width != self._w:
            self._w = width
            self.resize(width, self._height())
            if self._body is not None:
                self._body.setGeometry(22, HEADER + 44, width - 44, self.height() - HEADER - 60)
        if not self.isVisible():
            self.move(pos)
            return
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(460)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(pos)
        self._anim.start()

    def set_text(self, text: str) -> None:
        if self._text is not None:
            self._text.setPlainText(text)

    def restyle(self) -> None:
        self.setWindowTitle(f"{self._m.name} {t(TITLES[self.kind])}")
        if self._text is not None:
            a = self._m.accent
            self._text.setStyleSheet(
                "QPlainTextEdit{background:transparent;color:rgba(235,232,228,220);"
                f"selection-background-color:rgba({a.red()},{a.green()},{a.blue()},110);}}"
                "QScrollBar:vertical{background:transparent;width:6px;}"
                f"QScrollBar::handle:vertical{{background:rgba({a.red()},{a.green()},{a.blue()},140);min-height:24px;}}"
                "QScrollBar::add-line,QScrollBar::sub-line{height:0;}"
            )
        if self.tool is not None:
            self.tool.persona = self._m.name
            self.tool.restyle(self._m.accent)
        self.update()

    def _height(self) -> int:
        if self.kind == "tasks":
            return HEADER + 34 + max(1, min(6, len(self._m.tasks()))) * 56 + 18
        if self.kind == "system":
            return HEADER + 34 + 4 * 42 + 14
        if self.tool is not None:
            return int(self.tool.panel_height * max(self._w, 360) / getattr(self.tool, "panel_width", 620))
        if self._text is None:
            return 380
        lines = self._text.document().lineCount()
        body = lines * (self._text.fontMetrics().lineSpacing() + 1) + 16
        return int(min(max(HEADER + 44 + body + 18, 160), 380))

    def _tick(self) -> None:
        if self._closing is not None:
            k = (time.monotonic() - self._closing) / CLOSE_S
            if k >= 1.0:
                self._closing = None
                self.hide()
                return
            self.setWindowOpacity(1.0 - k)
        elif self.isVisible():
            self.setWindowOpacity(min(1.0, self.reveal() * 1.6))
        if self._body is not None:
            self._body.setVisible(self.reveal() >= 1.0)
        h = self._height()
        if self.height() != h or self.width() != self._w:
            self.resize(self._w, h)
            if self._body is not None:
                self._body.setGeometry(22, HEADER + 44, self._w - 44, h - HEADER - 60)
        if self.tool is not None and getattr(self.tool, "live", False) and self.isVisible():
            self.tool.update()
        self.update()

    def mousePressEvent(self, ev) -> None:
        pos = ev.position()
        if pos.y() <= HEADER and pos.x() >= self._w - 38:
            self.close_animated()
            return
        if pos.y() <= HEADER:
            self._drag = ev.globalPosition() - QPointF(self.pos())

    def mouseMoveEvent(self, ev) -> None:
        if self._drag is not None:
            self.move((ev.globalPosition() - self._drag).toPoint())

    def mouseReleaseEvent(self, _ev) -> None:
        self._drag = None

    def _shape(self) -> QPainterPath:
        w, h, c = self.width() - 1.0, self.height() - 1.0, 14.0
        path = QPainterPath()
        path.moveTo(c, 0.5)
        path.lineTo(w - c * 2.2, 0.5)
        path.lineTo(w - c * 1.2, 10.0)
        path.lineTo(w, 10.0)
        path.lineTo(w, h - c)
        path.lineTo(w - c, h)
        path.lineTo(c * 2.2, h)
        path.lineTo(c * 1.2, h - 10.0)
        path.lineTo(0.5, h - 10.0)
        path.lineTo(0.5, c)
        path.closeSubpath()
        return path

    def paintEvent(self, _ev) -> None:
        a = self._m.accent
        now = time.monotonic()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        shape = self._shape()
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0.0, QColor(16, 15, 18, 246))
        g.setColorAt(1.0, QColor(5, 5, 7, 250))
        p.fillPath(shape, g)
        for y in range(HEADER + 2, self.height() - 12, 3):
            p.fillRect(QRectF(2, y, self.width() - 4, 1), QColor(255, 255, 255, 5))
        p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 170), 1.2))
        p.drawPath(shape)
        p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 40), 5.0))
        p.drawPath(shape)
        self._paint_header(p, a, now)
        rev = self.reveal()
        edge = HEADER + 8 + (self.height() - HEADER - 8) * rev
        p.save()
        p.setClipRect(QRectF(0, HEADER + 8, self.width(), edge - HEADER - 8))
        if self.kind == "tasks":
            self._paint_tasks(p, a, now)
        elif self.kind == "system":
            self._paint_system(p, a)
        else:
            self._paint_result_head(p, a)
        p.restore()
        if rev < 1.0:
            p.fillRect(QRectF(10, edge - 1, self.width() - 20, 2), QColor(a.red(), a.green(), a.blue(), int(255 * (1.0 - rev * 0.6))))
            p.fillRect(QRectF(10, edge - 5, self.width() - 20, 10), QColor(a.red(), a.green(), a.blue(), int(50 * (1.0 - rev))))
        p.end()

    def _paint_header(self, p: QPainter, a: QColor, now: float) -> None:
        p.setPen(QColor(a.red(), a.green(), a.blue(), 235))
        p.setFont(_font(10.5, bold=True))
        p.drawText(QRectF(24, 12, 300, 22), Qt.AlignmentFlag.AlignVCenter, f"{self._m.name}  //  {t(TITLES[self.kind])}")
        p.setFont(_font(9.0, mono=True))
        p.setPen(QColor(235, 232, 228, 150))
        p.drawText(QRectF(self._w - 150, 12, 100, 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, time.strftime("%H:%M:%S"))
        p.setPen(QPen(QColor(235, 232, 228, 170), 1.4))
        cx, cy = self._w - 24.0, 23.0
        p.drawLine(QPointF(cx - 5, cy - 5), QPointF(cx + 5, cy + 5))
        p.drawLine(QPointF(cx - 5, cy + 5), QPointF(cx + 5, cy - 5))
        n, x0, x1, y = 16, 24.0, self._w - 24.0, HEADER + 4.0
        seg = (x1 - x0) / n
        cyc = math.fmod(now / 1.4, 1.0)
        tri = 1.0 - abs(cyc * 2.0 - 1.0)
        head = round(tri * (n - 1))
        heading = 1 if cyc < 0.5 else -1
        for i in range(n):
            d = i - head
            level = math.exp(-0.62 * abs(d) ** 1.25) if d * heading <= 0 else 0.0
            col = QColor(a.red(), a.green(), a.blue(), int(28 + 227 * level))
            p.fillRect(QRectF(x0 + i * seg + 1, y, seg - 2, 4), col)

    def _paint_tasks(self, p: QPainter, a: QColor, now: float) -> None:
        tasks = self._m.tasks()[-6:]
        top = HEADER + 22.0
        if not tasks:
            p.setFont(_font(10.0, bold=True))
            p.setPen(QColor(235, 232, 228, 110))
            p.drawText(QRectF(0, top, self._w, 56), Qt.AlignmentFlag.AlignCenter, t("AKTİF GÖREV YOK"))
            return
        for i, rec in enumerate(reversed(tasks)):
            y = top + i * 56.0
            running = rec.status == "running"
            err = rec.status == "error"
            p.fillRect(QRectF(22, y + 4, 3, 44), QColor(a.red(), a.green(), a.blue(), 255 if err else 230 if running else 70))
            p.setFont(_font(10.0, bold=True))
            p.setPen(QColor(240, 237, 232, 235))
            p.drawText(QRectF(34, y + 2, 230, 20), Qt.AlignmentFlag.AlignVCenter, f"{rec.agent.upper()}  ·  {Path(rec.project_path).name}")
            status = t(STATUS_TEXT.get(rec.status, rec.status.upper()))
            p.setFont(_font(8.5, bold=True))
            if err:
                tw = p.fontMetrics().horizontalAdvance(status) + 14
                p.fillRect(QRectF(self._w - 106 - tw, y + 4, tw, 17), a)
                p.setPen(QColor(12, 12, 14))
                p.drawText(QRectF(self._w - 106 - tw, y + 4, tw, 17), Qt.AlignmentFlag.AlignCenter, status)
            else:
                p.setPen(QColor(a.red(), a.green(), a.blue(), 255) if running else QColor(163, 161, 160))
                p.drawText(QRectF(self._w - 196, y + 2, 90, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, status)
            elapsed = (now if running else rec.ended or now) - rec.started if rec.started else 0.0
            p.setFont(_font(9.5, mono=True))
            p.setPen(QColor(235, 232, 228, 200))
            p.drawText(QRectF(self._w - 100, y + 2, 76, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, fmt_elapsed(elapsed))
            p.setFont(_font(9.0, mono=True))
            p.setPen(QColor(163, 161, 160))
            line = rec.last_line or rec.prompt.replace("\n", " ")
            p.drawText(QRectF(34, y + 22, self._w - 60, 16), Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, self._w - 60))
            if running:
                n, x0 = 32, 34.0
                seg = (self._w - 58.0) / n
                head = (now * 18.0) % (n + 8)
                for k in range(n):
                    d = head - k
                    level = max(0.0, 1.0 - d / 8.0) if 0 <= d else 0.0
                    p.fillRect(QRectF(x0 + k * seg, y + 42, seg - 2, 3), QColor(a.red(), a.green(), a.blue(), int(30 + 200 * level)))
            p.fillRect(QRectF(34, y + 52, self._w - 58, 1), QColor(255, 255, 255, 14))

    def _paint_system(self, p: QPainter, a: QColor) -> None:
        top = HEADER + 24.0
        n = 30
        for i, (label, (frac, text)) in enumerate(self._m.sampler.stats.items()):
            y = top + i * 42.0
            p.setFont(_font(10.0, bold=True))
            p.setPen(QColor(240, 237, 232, 220))
            p.drawText(QRectF(24, y, 60, 22), Qt.AlignmentFlag.AlignVCenter, label)
            p.setFont(_font(9.5, mono=True))
            p.setPen(QColor(235, 232, 228, 190))
            p.drawText(QRectF(self._w - 136, y, 112, 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
            lit = lit_segments(frac, n)
            x0, seg = 24.0, (self._w - 48.0) / n
            for k in range(n):
                on = k < lit
                rect = QRectF(x0 + k * seg + 1, y + 25, seg - 3, 9)
                if on and k >= n * 0.8:
                    p.fillRect(rect.adjusted(-2, -2, 2, 2), QColor(a.red(), a.green(), a.blue(), 128))
                if on and k >= n * 0.9:
                    col = QColor(255, 255, 255)
                elif on and k >= n * 0.8:
                    col = QColor(255, 224, 122) if a.green() > 150 else QColor(255, 122, 110)
                elif on:
                    col = QColor(a.red(), a.green(), a.blue(), 235)
                else:
                    col = QColor(a.red(), a.green(), a.blue(), 26)
                p.fillRect(rect, col)

    def _paint_result_head(self, p: QPainter, a: QColor) -> None:
        p.setFont(_font(9.5, bold=True))
        p.setPen(a if self.tool is None and self._m.result_error else QColor(240, 237, 232, 210))
        title = self.tool.subtitle if self.tool is not None else self._m.result_title or t("SON GÖREV")
        p.drawText(QRectF(24, HEADER + 18, self._w - 48, 18), Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, self._w - 48))


class HudManager(QObject):
    request = pyqtSignal(str, str)
    _sig_mode = pyqtSignal(str, float)

    def __init__(self, bus, tasks_provider: Callable[[], list], sampler: SystemSampler | None = None) -> None:
        super().__init__()
        self.tasks = tasks_provider
        self.sampler = sampler or SystemSampler()
        self.accent = QColor(KITT_ACCENT)
        self.name = "K.I.T.T."
        self.result_title = ""
        self.result_error = False
        self.panels: dict[str, HudPanel] = {}
        self.vault = ""
        self.on_timer_done = None
        self.on_calendar_delete = None
        self.on_service_toggle = None
        self.request.connect(self._handle)
        self._sig_mode.connect(self._apply_mode)
        bus.subscribe_mode(lambda name, value: self._sig_mode.emit(name, value))

    def _apply_mode(self, name: str, value: float) -> None:
        if name != "karr":
            return
        karr = value >= 0.5
        self.accent = QColor(KARR_ACCENT if karr else KITT_ACCENT)
        self.name = "K.A.R.R." if karr else "K.I.T.T."
        for panel in self.panels.values():
            panel.restyle()

    def _place(self, panel: HudPanel) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        offset = KINDS.index(panel.kind)
        panel.move(area.right() - panel.width() - 24 - offset * 28, area.top() + 24 + offset * 36)

    def _area(self) -> QRect:
        screen = QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1040)

    def _ensure(self, kind: str) -> HudPanel:
        if kind not in self.panels:
            self._handle(kind, "")
        return self.panels[kind]

    def arrange(self, preset: str) -> None:
        shown = {k: p for k, p in self.panels.items() if p.isVisible() and p._closing is None}
        if not shown:
            shown = {"tasks": self._ensure("tasks")}
        sizes = {k: (p._w, p._height()) for k, p in shown.items()}
        for k, pos in layout_positions(preset, sizes, self._area()).items():
            shown[k].glide(pos)

    def move_panel(self, kind: str, where: str) -> None:
        panel = self._ensure(kind)
        panel.glide(corner_position(where, (panel._w, panel._height()), self._area()))

    def size_panel(self, kind: str, size: str) -> None:
        panel = self._ensure(kind)
        width = SIZES[size]
        area = self._area()
        x = min(panel.x(), area.right() - width - MARGIN)
        panel.glide(QPoint(max(area.left(), x), panel.y()), width)

    def _handle(self, kind: str, arg: str) -> None:
        if kind == "layout":
            self.arrange(arg)
            return
        if kind == "move":
            self.move_panel(*arg.split("|"))
            return
        if kind == "size":
            self.size_panel(*arg.split("|"))
            return
        if kind == "image_op":
            panel = self.panels.get("image")
            if panel is not None and panel.tool is not None:
                op, _, value = arg.partition("|")
                try:
                    panel.tool.apply(op, value)
                except (ValueError, OSError):
                    panel.tool._note(t("İŞLEM UYGULANAMADI"))
            return
        if kind == "hide":
            if arg:
                targets = [arg] if arg in self.panels else []
            else:
                targets = list(self.panels)
            for k in targets:
                self.panels[k].close_animated()
            if "system" in targets:
                self.sampler.stop()
            return
        if kind not in KINDS:
            return
        panel = self.panels.get(kind)
        if panel is None:
            panel = HudPanel(kind, self)
            self.panels[kind] = panel
            panel.restyle()
            self._place(panel)
        if kind == "system":
            self.sampler.start()
        if kind == "result":
            done = [t for t in self.tasks() if t.status in ("done", "error", "cancelled")]
            self.result_error = False
            if arg:
                self.result_title, body = t("NOT"), arg
            elif done:
                last = done[-1]
                self.result_title = f"{last.agent.upper()} · {Path(last.project_path).name} · {t(STATUS_TEXT.get(last.status, last.status))}"
                body = last.output or last.last_line or t("Çıktı yok.")
                if last.status == "error":
                    self.result_error = True
                    body = last.output or last.last_line or t("Ayrıntı yok.")
            else:
                self.result_title, body = t("SON GÖREV"), t("Henüz biten görev yok.")
            panel.set_text(body)
        tool = panel.tool
        if kind == "terminal":
            tool.tasks = self.tasks
        if kind == "timer":
            tool.on_done = self.on_timer_done
            if arg.strip().lower() in ("stop", "dur", "iptal", "cancel"):
                tool.stop()
            elif arg:
                try:
                    tool.start(arg)
                except ValueError:
                    tool._note(t("SÜRE ANLAŞILAMADI"))
        if kind == "weather" and arg:
            tool.load(arg)
        if kind == "calendar":
            tool.on_delete = self.on_calendar_delete
            if arg:
                tool.load(arg)
        if kind == "integrations":
            tool.on_toggle = self.on_service_toggle
            if arg:
                tool.load(arg)
        if kind == "files" and arg:
            tool.search(arg)
        if kind == "note":
            tool.vault = self.vault
            op, _, value = arg.partition("|")
            if op == "add" and value.strip():
                tool.add(value)
            else:
                tool.show_note(value if op == "show" else arg)
        if kind in ("map", "image") and arg:
            panel.tool.show_place(arg) if kind == "map" else panel.tool.load(arg)
        if kind == "diff":
            done = [t for t in self.tasks() if t.status == "done"]
            repo = arg or (done[-1].project_path if done else "")
            if done:
                prompt = " ".join(done[-1].prompt.split())
                panel.tool.message = lambda: f"K.I.T.T.: {prompt[:68]}" if prompt else "Update from K.I.T.T."
            if repo:
                panel.tool.load(repo)
            else:
                panel.tool._note(t("PROJE YOK"))
        panel._closing = None
        panel.setWindowOpacity(1.0)
        panel.show()
        panel.raise_()

    def show(self, kind: str, arg: str = "") -> None:
        self.request.emit(kind, arg)

    def hide(self, kind: str = "") -> None:
        self.request.emit("hide", kind)

    def close(self) -> None:
        self.sampler.stop()
        for panel in self.panels.values():
            panel.close()
