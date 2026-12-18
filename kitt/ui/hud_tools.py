from __future__ import annotations

import html
import json
import math
import os
import queue
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QTransform
from PyQt6.QtWidgets import QPushButton, QTextEdit, QWidget
from kitt.core.i18n import t

USER_AGENT = "KITT-desktop/1.0 (personal desktop assistant)"
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
GEOCODE_URL = "https://nominatim.openstreetmap.org/search?"
ROUTE_URL = "https://router.project-osrm.org/route/v1/driving/{a};{b}?overview=full&geometries=geojson"
CROPS = ("sol_yari", "sag_yari", "ust_yari", "alt_yari", "orta", "kare")
IMAGE_OPS = ("zoom", "rotate", "flip", "crop", "brightness", "contrast", "reset", "save")
TILE_CACHE = 300
TILE_RETRY_S = 60.0


def short_stat(stat: str) -> str:
    nums = {k: int(v) for v, k in re.findall(r"(\d+) (file|insertion|deletion)", stat)}
    if not nums:
        return stat.upper()
    return f"{nums.get('file', 0)} {t('DOSYA')}  ·  +{nums.get('insertion', 0)} −{nums.get('deletion', 0)}"


def _cache_root() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home()) / "KITT"


def lonlat_to_px(lon: float, lat: float, z: int) -> tuple[float, float]:
    n = 256.0 * 2**z
    lat = max(min(lat, 85.0511), -85.0511)
    x = (lon + 180.0) / 360.0 * n
    r = math.radians(lat)
    y = (1.0 - math.log(math.tan(r) + 1.0 / math.cos(r)) / math.pi) / 2.0 * n
    return x, y


def px_to_lonlat(x: float, y: float, z: int) -> tuple[float, float]:
    n = 256.0 * 2**z
    lon = x / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / n))))
    return lon, lat


def stylize_tile(png: bytes, accent: QColor) -> QImage:
    img = QImage.fromData(png).convertToFormat(QImage.Format.Format_RGBA8888)
    h, w = img.height(), img.width()
    arr = np.frombuffer(img.constBits().asstring(h * w * 4), dtype=np.uint8).reshape(h, w, 4).astype(np.float32)
    lum = (arr[..., 0] * 0.30 + arr[..., 1] * 0.59 + arr[..., 2] * 0.11) / 255.0
    ink = np.clip((1.0 - lum) * 1.25 - 0.08, 0.0, 1.0)
    roads = np.clip((lum - 0.93) * 14.0, 0.0, 1.0)
    base = np.array([8.0, 8.0, 11.0])
    acc = np.array([accent.red(), accent.green(), accent.blue()], dtype=np.float32)
    rgb = base + ink[..., None] * np.array([46.0, 44.0, 50.0]) + roads[..., None] * acc * 0.55
    out = np.dstack([np.clip(rgb, 0, 255), np.full((h, w), 255.0)]).astype(np.uint8)
    q = QImage(out.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888)
    return q.copy()


def http_get(url: str, timeout: float = 10.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


class _Panel(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.accent = QColor(255, 38, 38)
        self.subtitle = ""

    def restyle(self, accent: QColor) -> None:
        self.accent = QColor(accent)
        self.update()

    def _note(self, text: str) -> None:
        self.subtitle = text
        if self.parent() is not None:
            self.parent().update()


class MapView(_Panel):
    panel_height = 480
    _sig_tile = pyqtSignal()
    _sig_result = pyqtSignal(object)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.lon, self.lat, self.zoom = 28.9784, 41.0082, 11
        self.markers: list[tuple[float, float, str]] = []
        self.route: list[tuple[float, float]] = []
        self._tiles: OrderedDict[tuple, QImage] = OrderedDict()
        self._raw: OrderedDict[tuple[int, int, int], bytes] = OrderedDict()
        self._pending: set[tuple[int, int, int]] = set()
        self._failed: dict[tuple[int, int, int], float] = {}
        self._cache_lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._drag: QPointF | None = None
        self._last_geo = 0.0
        self._sig_tile.connect(self.update)
        self._sig_result.connect(self._apply_result)
        for _ in range(2):
            threading.Thread(target=self._tile_worker, daemon=True).start()
        self.subtitle = "İSTANBUL"

    @property
    def live(self) -> bool:
        return bool(self.markers)

    def restyle(self, accent: QColor) -> None:
        self._tiles.clear()
        super().restyle(accent)

    @staticmethod
    def _remember(cache: OrderedDict, key, value) -> None:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > TILE_CACHE:
            cache.popitem(last=False)

    def _tile_worker(self) -> None:
        while True:
            key = self._queue.get()
            z, x, y = key
            path = _cache_root() / "tiles" / str(z) / str(x) / f"{y}.png"
            try:
                if path.exists():
                    data = path.read_bytes()
                else:
                    data = http_get(TILE_URL.format(z=z, x=x, y=y))
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                with self._cache_lock:
                    self._remember(self._raw, key, data)
                    self._failed.pop(key, None)
            except Exception:
                with self._cache_lock:
                    self._failed[key] = time.monotonic()
            with self._cache_lock:
                self._pending.discard(key)
            self._sig_tile.emit()

    def _tile(self, z: int, x: int, y: int) -> QImage | None:
        n = 2**z
        key = (z, x % n, y)
        if y < 0 or y >= n:
            return None
        styled_key = (key, self.accent.rgb())
        styled = self._tiles.get(styled_key)
        if styled is not None:
            self._tiles.move_to_end(styled_key)
            return styled
        with self._cache_lock:
            raw = self._raw.get(key)
            if raw is None:
                failed_at = self._failed.get(key)
                if key not in self._pending and (failed_at is None or time.monotonic() - failed_at >= TILE_RETRY_S):
                    self._pending.add(key)
                    self._queue.put(key)
                return None
        try:
            styled = stylize_tile(raw, self.accent)
        except Exception:
            return None
        self._remember(self._tiles, styled_key, styled)
        return styled

    def show_place(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        parts = re.split(r"\s*(?:->|→| ile | to )\s*", text, maxsplit=1)
        self._note(f"ARANIYOR: {text.upper()}")
        threading.Thread(target=self._lookup, args=(parts,), daemon=True).start()

    def _geocode(self, q: str) -> tuple[float, float, str, list | None]:
        wait = 1.1 - (time.monotonic() - self._last_geo)
        if wait > 0:
            time.sleep(wait)
        self._last_geo = time.monotonic()
        data = json.loads(http_get(GEOCODE_URL + urllib.parse.urlencode({"q": q, "format": "json", "limit": 1})))
        if not data:
            raise LookupError(q)
        hit = data[0]
        return float(hit["lon"]), float(hit["lat"]), hit.get("display_name", q), hit.get("boundingbox")

    def _lookup(self, parts: list[str]) -> None:
        try:
            if len(parts) == 2:
                a = self._geocode(parts[0])
                b = self._geocode(parts[1])
                url = ROUTE_URL.format(a=f"{a[0]},{a[1]}", b=f"{b[0]},{b[1]}")
                route = json.loads(http_get(url))["routes"][0]
                self._sig_result.emit({"route": route, "a": a, "b": b, "names": parts})
            else:
                self._sig_result.emit({"place": self._geocode(parts[0]), "name": parts[0]})
        except Exception:
            self._sig_result.emit({"error": " → ".join(parts)})

    def _apply_result(self, res: dict) -> None:
        if "error" in res:
            self._note(f"BULUNAMADI: {res['error'].upper()}")
            return
        if "place" in res:
            lon, lat, name, bbox = res["place"]
            self.lon, self.lat = lon, lat
            self.zoom = self._fit_zoom(bbox) if bbox else 14
            self.markers = [(lon, lat, res["name"])]
            self.route = []
            self._note(name.split(",")[0].upper() + "  ·  " + ", ".join(p.strip() for p in name.split(",")[1:3]).upper())
        else:
            coords = [(c[0], c[1]) for c in res["route"]["geometry"]["coordinates"]]
            self.route = coords
            a, b = res["a"], res["b"]
            self.markers = [(a[0], a[1], res["names"][0]), (b[0], b[1], res["names"][1])]
            lons, lats = [c[0] for c in coords], [c[1] for c in coords]
            self.lon, self.lat = (min(lons) + max(lons)) / 2, (min(lats) + max(lats)) / 2
            self.zoom = self._fit_zoom([min(lats), max(lats), min(lons), max(lons)])
            km = res["route"]["distance"] / 1000.0
            mins = res["route"]["duration"] / 60.0
            self._note(f"{res['names'][0].upper()} → {res['names'][1].upper()}  ·  {km:.1f} KM  ·  {mins:.0f} " + t("DK"))
        self.update()

    def _fit_zoom(self, bbox) -> int:
        s, n, w, e = (float(v) for v in bbox)
        for z in range(17, 1, -1):
            x0, y0 = lonlat_to_px(w, n, z)
            x1, y1 = lonlat_to_px(e, s, z)
            if abs(x1 - x0) < self.width() * 0.8 and abs(y1 - y0) < self.height() * 0.8:
                return z
        return 2

    def set_zoom(self, z: int) -> None:
        self.zoom = max(2, min(18, z))
        self.update()

    def wheelEvent(self, ev) -> None:
        self.set_zoom(self.zoom + (1 if ev.angleDelta().y() > 0 else -1))

    def mousePressEvent(self, ev) -> None:
        self._drag = ev.position()

    def mouseMoveEvent(self, ev) -> None:
        if self._drag is None:
            return
        d = ev.position() - self._drag
        self._drag = ev.position()
        cx, cy = lonlat_to_px(self.lon, self.lat, self.zoom)
        self.lon, self.lat = px_to_lonlat(cx - d.x(), cy - d.y(), self.zoom)
        self.update()

    def mouseReleaseEvent(self, _ev) -> None:
        self._drag = None

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h, z = self.width(), self.height(), self.zoom
        p.fillRect(self.rect(), QColor(8, 8, 11))
        cx, cy = lonlat_to_px(self.lon, self.lat, z)
        ox, oy = cx - w / 2, cy - h / 2
        for tx in range(int(ox // 256), int((ox + w) // 256) + 1):
            for ty in range(int(oy // 256), int((oy + h) // 256) + 1):
                img = self._tile(z, tx, ty)
                if img is not None:
                    p.drawImage(QPointF(tx * 256 - ox, ty * 256 - oy), img)
        a = self.accent
        p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 22), 1))
        for gx in range(0, w, 48):
            p.drawLine(gx, 0, gx, h)
        for gy in range(0, h, 48):
            p.drawLine(0, gy, w, gy)
        if len(self.route) > 1:
            path = QPainterPath()
            for i, (lon, lat) in enumerate(self.route):
                x, y = lonlat_to_px(lon, lat, z)
                pt = QPointF(x - ox, y - oy)
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
            p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 70), 9, cap=Qt.PenCapStyle.RoundCap, join=Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
            p.setPen(QPen(a, 3, cap=Qt.PenCapStyle.RoundCap, join=Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
        pulse = (time.monotonic() * 0.9) % 1.0
        for lon, lat, label in self.markers:
            x, y = lonlat_to_px(lon, lat, z)
            pt = QPointF(x - ox, y - oy)
            p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), int(200 * (1 - pulse))), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pt, 8 + 22 * pulse, 8 + 22 * pulse)
            diamond = QPainterPath()
            diamond.moveTo(pt + QPointF(0, -9))
            diamond.lineTo(pt + QPointF(7, 0))
            diamond.lineTo(pt + QPointF(0, 9))
            diamond.lineTo(pt + QPointF(-7, 0))
            diamond.closeSubpath()
            p.fillPath(diamond, a)
            p.setPen(QColor(245, 242, 238))
            f = QFont("Bahnschrift", 1)
            f.setPointSizeF(8.5)
            f.setBold(True)
            p.setFont(f)
            text = label.upper()
            tw = p.fontMetrics().horizontalAdvance(text)
            p.drawText(pt + QPointF(34 if pt.x() + 34 + tw <= w - 4 else -34 - tw, 4), text)
        p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 120), 1))
        p.drawLine(QPointF(w / 2 - 10, h / 2), QPointF(w / 2 + 10, h / 2))
        p.drawLine(QPointF(w / 2, h / 2 - 10), QPointF(w / 2, h / 2 + 10))
        f = QFont("Consolas", 1)
        f.setPointSizeF(7.5)
        p.setFont(f)
        p.setPen(QColor(200, 196, 192, 170))
        p.drawText(QRectF(0, h - 16, w - 6, 14), Qt.AlignmentFlag.AlignRight, t("© OpenStreetMap katkıcıları"))
        p.drawText(QRectF(6, h - 16, 200, 14), Qt.AlignmentFlag.AlignLeft, f"{self.lat:.4f}  {self.lon:.4f}  Z{z}")
        p.end()


def _qimage_to_array(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    h, w = img.height(), img.width()
    return np.frombuffer(img.constBits().asstring(img.bytesPerLine() * h), dtype=np.uint8).reshape(h, img.bytesPerLine() // 4, 4)[:, :w].copy()


def _array_to_qimage(arr: np.ndarray) -> QImage:
    h, w = arr.shape[:2]
    return QImage(np.ascontiguousarray(arr).tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()


def adjust_image(img: QImage, brightness: float, contrast: float) -> QImage:
    if brightness == 0 and contrast == 0:
        return img
    arr = _qimage_to_array(img).astype(np.float32)
    rgb = arr[..., :3]
    rgb = (rgb - 128.0) * (1.0 + contrast / 100.0) + 128.0 + brightness * 2.55
    arr[..., :3] = np.clip(rgb, 0, 255)
    return _array_to_qimage(arr.astype(np.uint8))


def crop_rect(name: str, w: int, h: int) -> tuple[int, int, int, int]:
    if name == "sol_yari":
        return 0, 0, w // 2, h
    if name == "sag_yari":
        return w // 2, 0, w - w // 2, h
    if name == "ust_yari":
        return 0, 0, w, h // 2
    if name == "alt_yari":
        return 0, h // 2, w, h - h // 2
    if name == "orta":
        return w // 4, h // 4, w // 2, h // 2
    if name == "kare":
        s = min(w, h)
        return (w - s) // 2, (h - s) // 2, s, s
    nums = [float(v) for v in re.findall(r"\d+(?:\.\d+)?", name)]
    if len(nums) == 4:
        x, y, cw, ch = nums
        x0, y0 = int(w * x / 100), int(h * y / 100)
        return x0, y0, max(1, min(w - x0, int(w * cw / 100))), max(1, min(h - y0, int(h * ch / 100)))
    raise ValueError(name)


class ImageView(_Panel):
    panel_height = 520

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.path: Path | None = None
        self.src = QImage()
        self.reset()
        self._drag: QPointF | None = None
        self._sel: tuple[QPointF, QPointF] | None = None

    def reset(self) -> None:
        self.crop: tuple[int, int, int, int] | None = None
        self.rotation = 0
        self.flip_h = False
        self.flip_v = False
        self.brightness = 0.0
        self.contrast = 0.0
        self.scale = 0.0
        self.pan = QPointF(0, 0)
        self._cache: QImage | None = None

    def load(self, path: str) -> bool:
        p = Path(path.strip().strip('"'))
        img = QImage(str(p))
        if img.isNull():
            self._note(t("AÇILAMADI: {name}", name=p.name.upper()))
            return False
        self.path, self.src = p, img
        self.reset()
        self._refresh_note()
        self.update()
        return True

    def _refresh_note(self) -> None:
        img = self.processed()
        bits = [self.path.name if self.path else "", f"{img.width()}×{img.height()}"]
        if self.rotation:
            bits.append(f"{self.rotation}°")
        if self.brightness or self.contrast:
            bits.append(f"P{self.brightness:+.0f} K{self.contrast:+.0f}")
        self._note("  ·  ".join(bits).upper())

    def processed(self) -> QImage:
        if self._cache is None:
            img = self.src
            if self.crop:
                img = img.copy(*self.crop)
            img = adjust_image(img, self.brightness, self.contrast)
            t = QTransform().rotate(self.rotation).scale(-1 if self.flip_h else 1, -1 if self.flip_v else 1)
            self._cache = img.transformed(t, Qt.TransformationMode.SmoothTransformation)
        return self._cache

    def apply(self, op: str, value: str = "") -> str:
        if self.src.isNull():
            raise ValueError("no image")
        value = value.strip().lower()
        if op == "zoom":
            self.scale = 0.0 if value in ("", "sigdir", "fit") else max(0.05, min(16.0, float(value.replace("x", ""))))
        elif op == "rotate":
            self.rotation = (self.rotation + int(float(value or 90))) % 360
        elif op == "flip":
            if value.startswith("v") or value.startswith("dik"):
                self.flip_v = not self.flip_v
            else:
                self.flip_h = not self.flip_h
        elif op == "crop":
            base = self.src if self.crop is None else self.src.copy(*self.crop)
            tf = QTransform().rotate(self.rotation).scale(-1 if self.flip_h else 1, -1 if self.flip_v else 1)
            shown = tf.mapRect(QRectF(0, 0, base.width(), base.height()))
            dx, dy, dw, dh = crop_rect(value, round(shown.width()), round(shown.height()))
            back = tf.inverted()[0].mapRect(QRectF(shown.left() + dx, shown.top() + dy, dw, dh)).toAlignedRect()
            back = back.intersected(base.rect())
            x, y, w, h = back.x(), back.y(), back.width(), back.height()
            ox, oy = (self.crop[0], self.crop[1]) if self.crop else (0, 0)
            self.crop = (ox + x, oy + y, w, h)
        elif op == "brightness":
            self.brightness = max(-100.0, min(100.0, self.brightness + float(value or 15)))
        elif op == "contrast":
            self.contrast = max(-100.0, min(100.0, self.contrast + float(value or 15)))
        elif op == "reset":
            self.reset()
        elif op == "save":
            return self.save()
        else:
            raise ValueError(op)
        if op != "zoom":
            self._cache = None
        self._refresh_note()
        self.update()
        return ""

    def save(self) -> str:
        assert self.path is not None
        out = self.path.with_name(f"{self.path.stem}_kitt_{time.strftime('%Y%m%d_%H%M%S')}.png")
        if not self.processed().save(str(out)):
            raise OSError(str(out))
        self._note(t("KAYDEDİLDİ: {name}", name=out.name.upper()))
        return str(out)

    def _fit(self, img: QImage) -> float:
        if img.isNull():
            return 1.0
        return min(self.width() / img.width(), self.height() / img.height(), 1.0) * 0.96

    def _target(self) -> tuple[QImage, QRectF]:
        img = self.processed()
        s = self.scale or self._fit(img)
        w, h = img.width() * s, img.height() * s
        return img, QRectF((self.width() - w) / 2 + self.pan.x(), (self.height() - h) / 2 + self.pan.y(), w, h)

    def wheelEvent(self, ev) -> None:
        img = self.processed()
        cur = self.scale or self._fit(img)
        self.scale = max(0.05, min(16.0, cur * (1.15 if ev.angleDelta().y() > 0 else 1 / 1.15)))
        self.update()

    def mousePressEvent(self, ev) -> None:
        if ev.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._sel = (ev.position(), ev.position())
        else:
            self._drag = ev.position()

    def mouseMoveEvent(self, ev) -> None:
        if self._sel is not None:
            self._sel = (self._sel[0], ev.position())
        elif self._drag is not None:
            self.pan += ev.position() - self._drag
            self._drag = ev.position()
        self.update()

    def mouseReleaseEvent(self, _ev) -> None:
        if self._sel is not None and not self.src.isNull() and self.rotation == 0 and not (self.flip_h or self.flip_v):
            img, rect = self._target()
            a, b = self._sel
            sel = QRectF(a, b).normalized().intersected(rect)
            if sel.width() > 6 and sel.height() > 6:
                k = img.width() / rect.width()
                x, y = int((sel.left() - rect.left()) * k), int((sel.top() - rect.top()) * k)
                ox, oy = (self.crop[0], self.crop[1]) if self.crop else (0, 0)
                self.crop = (ox + x, oy + y, max(1, int(sel.width() * k)), max(1, int(sel.height() * k)))
                self._cache = None
                self.pan = QPointF(0, 0)
                self._refresh_note()
        self._sel = None
        self._drag = None
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor(6, 6, 8))
        a = self.accent
        for x in range(0, self.width(), 16):
            for y in range(0, self.height(), 16):
                if (x // 16 + y // 16) % 2 == 0:
                    p.fillRect(x, y, 16, 16, QColor(14, 14, 17))
        if not self.src.isNull():
            img, rect = self._target()
            p.drawImage(rect, img)
            p.setPen(QPen(QColor(a.red(), a.green(), a.blue(), 150), 1))
            p.drawRect(rect)
            for cx, cy in ((rect.left(), rect.top()), (rect.right(), rect.top()), (rect.left(), rect.bottom()), (rect.right(), rect.bottom())):
                p.fillRect(QRectF(cx - 3, cy - 3, 6, 6), a)
        else:
            p.setPen(QColor(200, 196, 192, 120))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, t("GÖRÜNTÜ YOK"))
        if self._sel is not None:
            p.setPen(QPen(a, 1, Qt.PenStyle.DashLine))
            p.fillRect(QRectF(*self._sel).normalized(), QColor(a.red(), a.green(), a.blue(), 40))
            p.drawRect(QRectF(*self._sel).normalized())
        p.end()


def classify_diff_line(line: str) -> str:
    if line.startswith(("+++", "---", "diff --git", "index ")):
        return "meta"
    if line.startswith("@@"):
        return "hunk"
    if line.startswith("+"):
        return "add"
    if line.startswith("-"):
        return "del"
    return "ctx"


def read_git_diff(repo: str, max_lines: int = 3000) -> tuple[str, str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, creationflags=flags,
        ).stdout

    body = git("diff", "HEAD")
    stat = git("diff", "HEAD", "--shortstat").strip()
    title = t("ÇALIŞMA KOPYASI")
    if not body.strip():
        body = git("show", "--format=%h %s", "HEAD")
        stat = git("show", "--shortstat", "--format=", "HEAD").strip()
        title = "SON COMMIT"
    lines = body.splitlines()
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [t("... {n} satır daha", n=len(lines) - max_lines)]
    return f"{Path(repo).name.upper()}  ·  {title}  ·  {short_stat(stat)}", "\n".join(lines)


def git_run(repo: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def git_action(repo: str, action: str, message: str = "") -> tuple[bool, str]:
    try:
        return git_undo(repo) if action == "undo" else git_commit(repo, message)
    except FileNotFoundError:
        return False, t("GIT BULUNAMADI")
    except subprocess.TimeoutExpired:
        return False, t("GIT ZAMAN AŞIMI")
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)[:120]


def git_undo(repo: str) -> tuple[bool, str]:
    stamp = time.strftime("%Y-%m-%d %H:%M")
    r = git_run(repo, "stash", "push", "--include-untracked", "-m", f"K.I.T.T. undo {stamp}")
    if r.returncode != 0:
        return False, (r.stderr or r.stdout).strip()[:120]
    if "No local changes" in r.stdout:
        return False, t("GERİ ALINACAK DEĞİŞİKLİK YOK")
    return True, t("GERİ ALINDI · GIT STASH İÇİNDE SAKLI")


def git_commit(repo: str, message: str) -> tuple[bool, str]:
    git_run(repo, "add", "-A")
    r = git_run(repo, "commit", "-m", message)
    if r.returncode != 0:
        return False, (r.stdout or r.stderr).strip().splitlines()[-1][:120] if (r.stdout or r.stderr).strip() else "COMMIT FAILED"
    return True, t("COMMIT EDİLDİ") + " · " + git_run(repo, "rev-parse", "--short", "HEAD").stdout.strip()


class DiffView(_Panel):
    panel_height = 560
    _sig_done = pyqtSignal(bool, str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._busy = False
        self._sig_done.connect(self._on_done)
        self.text = QTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.text.setFrameShape(QTextEdit.Shape.NoFrame)
        f = QFont("Consolas", 1)
        f.setPointSizeF(9.0)
        self.text.setFont(f)
        self._raw = ""
        self.repo = ""
        self.message = lambda: "Update from K.I.T.T."
        self._armed: tuple[str, float] | None = None
        self.btn_undo = QPushButton(self)
        self.btn_commit = QPushButton(self)
        self.btn_undo.clicked.connect(lambda: self._press("undo"))
        self.btn_commit.clicked.connect(lambda: self._press("commit"))
        for b in (self.btn_undo, self.btn_commit):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self._labels()
        self.restyle(self.accent)

    def _labels(self) -> None:
        armed = self._armed[0] if self._armed and time.monotonic() - self._armed[1] < 4.0 else ""
        self.btn_undo.setText(t("EMİN MİSİN?") if armed == "undo" else t("GERİ AL"))
        self.btn_commit.setText(t("EMİN MİSİN?") if armed == "commit" else t("COMMIT ET"))

    def _press(self, action: str) -> None:
        if not self.repo:
            self._note(t("PROJE YOK"))
            return
        if self._busy:
            return
        if not (self._armed and self._armed[0] == action and time.monotonic() - self._armed[1] < 4.0):
            self._armed = (action, time.monotonic())
            self._labels()
            QTimer.singleShot(4100, self._labels)
            return
        self._armed = None
        self._busy = True
        self._labels()
        self._note(t("ÇALIŞIYOR..."))
        repo, message = self.repo, self.message()
        threading.Thread(
            target=lambda: self._sig_done.emit(*git_action(repo, action, message)), name="kitt-git", daemon=True
        ).start()

    def _on_done(self, ok: bool, msg: str) -> None:
        self._busy = False
        self._labels()
        if ok:
            self.load(self.repo)
        self._note(msg.upper())

    def resizeEvent(self, ev) -> None:
        w, h = self.width(), self.height()
        self.text.setGeometry(0, 0, w, h - 40)
        self.btn_commit.setGeometry(w - 120, h - 32, 120, 30)
        self.btn_undo.setGeometry(w - 248, h - 32, 120, 30)
        super().resizeEvent(ev)

    def restyle(self, accent: QColor) -> None:
        super().restyle(accent)
        a = self.accent
        self.text.setStyleSheet(
            "QTextEdit{background:rgba(6,6,8,230);color:#c9c6c2;border:none;}"
            "QScrollBar{background:transparent;width:6px;height:6px;}"
            f"QScrollBar::handle{{background:rgba({a.red()},{a.green()},{a.blue()},140);}}"
            "QScrollBar::add-line,QScrollBar::sub-line{width:0;height:0;}"
        )
        for b in (self.btn_undo, self.btn_commit):
            b.setStyleSheet(
                f"QPushButton{{background:rgba(10,10,12,220);color:rgb({a.red()},{a.green()},{a.blue()});"
                f"border:1px solid rgba({a.red()},{a.green()},{a.blue()},130);font-family:Bahnschrift;font-size:11px;font-weight:bold;}}"
                f"QPushButton:hover{{background:rgba({a.red()},{a.green()},{a.blue()},55);}}"
            )
        if self._raw:
            self._render()

    def load(self, repo: str) -> None:
        self.repo = repo
        try:
            title, self._raw = read_git_diff(repo)
        except Exception:
            self._note("FARK OKUNAMADI")
            return
        self._note(title)
        self._render()

    def _render(self) -> None:
        a = self.accent
        colors = {
            "meta": f"rgb({a.red()},{a.green()},{a.blue()})",
            "hunk": "#8a8680",
            "add": "#7fe08a",
            "del": "#ff6a5e",
            "ctx": "#c9c6c2",
        }
        rows = []
        for line in self._raw.splitlines():
            kind = classify_diff_line(line)
            bg = {"add": "background:rgba(60,160,80,0.14);", "del": "background:rgba(220,60,50,0.14);"}.get(kind, "")
            weight = "font-weight:bold;" if kind == "meta" else ""
            rows.append(f'<div style="color:{colors[kind]};{bg}{weight}white-space:pre">{html.escape(line) or "&nbsp;"}</div>')
        self.text.setHtml("".join(rows) or f'<div style="color:#8a8680">{t("Değişiklik yok.")}</div>')
