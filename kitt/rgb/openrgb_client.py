from __future__ import annotations

import colorsys
import logging
import threading
import time

from kitt.config import KittConfig
from kitt.core.events import EventBus, KittState

_LOG = logging.getLogger("kitt.rgb")

_STATE_RGB: dict[KittState, tuple[int, int, int]] = {
    KittState.BOOT: (212, 30, 40),
    KittState.LISTENING: (184, 90, 24),
    KittState.THINKING: (27, 79, 156),
    KittState.SEARCHING: (27, 79, 156),
    KittState.WORKING: (158, 27, 36),
    KittState.SPEAKING: (212, 30, 40),
    KittState.APPROVAL_WAIT: (201, 122, 22),
    KittState.ERROR: (176, 22, 22),
}


_PARTY_NAMED_COLORS: dict[str, str] = {
    "kırmızı": "#FF1018",
    "kirmizi": "#FF1018",
    "red": "#FF1018",
    "mavi": "#1058FF",
    "blue": "#1058FF",
    "yeşil": "#12E840",
    "yesil": "#12E840",
    "green": "#12E840",
    "mor": "#9E18FF",
    "purple": "#9E18FF",
    "turuncu": "#FF6A00",
    "orange": "#FF6A00",
    "sarı": "#FFD000",
    "sari": "#FFD000",
    "yellow": "#FFD000",
    "altın": "#FFB800",
    "altin": "#FFB800",
    "gold": "#FFB800",
    "turkuaz": "#00E5FF",
    "camgöbeği": "#00E5FF",
    "cyan": "#00E5FF",
    "pembe": "#FF1890",
    "pink": "#FF1890",
    "beyaz": "#FFFFFF",
    "white": "#FFFFFF",
}


def resolve_party_color(arg: str) -> tuple[str, str] | None:
    cleaned = arg.strip().lower()
    if not cleaned:
        return None
    if cleaned in ("cycle", "döngü", "dongu", "renkli", "gökkuşağı", "gokkusagi", "rainbow"):
        return ("cycle", "")
    if cleaned in _PARTY_NAMED_COLORS:
        return ("single", _PARTY_NAMED_COLORS[cleaned])
    raw = cleaned.lstrip("#")
    if len(raw) == 6:
        try:
            int(raw, 16)
            return ("single", f"#{raw.upper()}")
        except ValueError:
            return None
    for name, hex_code in _PARTY_NAMED_COLORS.items():
        if name in cleaned:
            return ("single", hex_code)
    return None


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    cleaned = value.strip().lstrip("#")
    if len(cleaned) != 6:
        return (110, 20, 24)
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return (110, 20, 24)


def _is_mode_specific(dev) -> bool:
    modes = getattr(dev, "modes", None)
    idx = getattr(dev, "active_mode", None)
    if not modes or idx is None or not (0 <= idx < len(modes)):
        return False
    cm = getattr(modes[idx], "color_mode", None)
    cm_name = getattr(cm, "name", "")
    return cm_name == "MODE_SPECIFIC" or cm == 2


def _make_rgb_color(r: int, g: int, b: int):
    try:
        from openrgb.utils import RGBColor

        return RGBColor(r, g, b)
    except Exception:
        return type("RGBColor", (), {"red": r, "green": g, "blue": b})()


_KARR_RGB = (235, 170, 0)


def scanner_frame(n: int, phase: float) -> list[tuple[int, int, int]]:
    import math

    cyc = (phase / (2 * math.pi)) % 1.0
    tri = 1.0 - abs(cyc * 2.0 - 1.0)
    eased = tri * tri * (3.0 - 2.0 * tri)
    pos = (tri * 0.65 + eased * 0.35) * (n - 1)
    heading = 1.0 if cyc < 0.5 else -1.0
    out = []
    for i in range(n):
        d = i - math.floor(pos + 0.5)
        level = math.exp(-0.62 * abs(d) ** 1.25) if d * heading <= 0 else 0.0
        out.append((int(10 + 245 * level), int(2 + 10 * level), int(2 + 14 * level)))
    return out


class OpenRgbController:
    def __init__(self, cfg: KittConfig, bus: EventBus, threaded: bool = False) -> None:
        self._cfg = cfg
        self._bus = bus
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._threaded = threaded
        self._pending: tuple[tuple[int, int, int], bool] | None = None
        self._wake = threading.Event()
        self._writer: threading.Thread | None = None
        self._closing = False
        self._client = None
        self._baseline: list[list[tuple[int, int, int]]] = []
        self._state = KittState.IDLE
        self._last_amp_push = 0.0
        self._min_interval = 1.0 / 30.0
        self._retry_after = 0.0
        self._focus = False
        self._karr = False
        self._party = False
        self._party_hue = 0.0
        self._party_bass = 0.0
        self._party_prev_bass = 0.0
        self._last_ram_push = 0.0
        self._scan_stop = threading.Event()
        self._scan_thread: threading.Thread | None = None
        bus.subscribe_state(lambda s, _d: self.on_state_changed(s))
        bus.subscribe_amplitude(self.on_amplitude)
        bus.subscribe_spectrum(self.on_spectrum)
        bus.subscribe_mode(self.on_mode)

    @property
    def is_connected(self) -> bool:
        return self._client is not None

    def attach_client(self, client) -> None:
        with self._lock:
            self._client = client
            self._baseline = []
            for dev in getattr(client, "devices", []):
                for zone in getattr(dev, "zones", []):
                    zone_type = getattr(getattr(zone, "type", None), "name", "")
                    if zone_type == "LINEAR" and len(getattr(zone, "leds", ())) == 0 and callable(getattr(zone, "resize", None)):
                        try:
                            zone.resize(64)
                        except Exception:
                            pass
                modes = [getattr(m, "name", "") for m in getattr(dev, "modes", [])]
                dev_name = str(getattr(dev, "name", "")).lower()
                if callable(getattr(dev, "set_mode", None)) and modes:
                    preferred = "Static" if ("hyperx" in dev_name or "kingston" in dev_name) else "Direct"
                    if preferred in modes:
                        try:
                            dev.set_mode(preferred)
                        except Exception:
                            pass
                    elif "Direct" in modes:
                        try:
                            dev.set_mode("Direct")
                        except Exception:
                            pass
                snap = [(int(c.red), int(c.green), int(c.blue)) for c in getattr(dev, "colors", [])]
                self._baseline.append(snap)

    def connect(self) -> bool:
        if not self._cfg.openrgb_enabled:
            return False
        now = time.monotonic()
        if now < self._retry_after:
            return False
        try:
            from openrgb import OpenRGBClient

            client = OpenRGBClient(
                address=self._cfg.openrgb_host,
                port=int(self._cfg.openrgb_port),
                name="K.I.T.T.",
            )
            self._set_socket_timeout(client)
            self.attach_client(client)
            return True
        except Exception:
            self._retry_after = now + 5.0
            self._client = None
            return False

    def update_config(self, cfg: KittConfig) -> None:
        self._cfg = cfg
        if not cfg.openrgb_enabled:
            self.close()
        elif self._client is not None:
            if self._party and self._state not in (KittState.SPEAKING, KittState.LISTENING):
                with self._lock:
                    self._last_amp_push = 0.0
                    self._last_ram_push = 0.0
                self.on_amplitude(max(0.5, self._party_bass))
            elif self._state == KittState.IDLE:
                self.on_state_changed(KittState.IDLE)

    def _drop_client(self) -> None:
        old = self._client
        self._client = None
        self._retry_after = time.monotonic() + 5.0
        if old is not None:
            try:
                old.disconnect()
            except Exception:
                pass

    @staticmethod
    def _set_socket_timeout(client, seconds: float = 1.0) -> None:
        for holder in (client, getattr(client, "comms", None)):
            sock = getattr(holder, "sock", None)
            if sock is not None and callable(getattr(sock, "settimeout", None)):
                try:
                    sock.settimeout(seconds)
                except OSError:
                    pass

    def _apply_solid_locked(self, rgb: tuple[int, int, int], throttle_ram: bool = False) -> None:
        if self._client is None:
            return
        if not self._threaded:
            self._write_solid(self._client, rgb, throttle_ram)
            return
        self._pending = (rgb, throttle_ram)
        if self._writer is None or not self._writer.is_alive():
            self._closing = False
            self._writer = threading.Thread(target=self._writer_loop, name="kitt-rgb", daemon=True)
            self._writer.start()
        self._wake.set()

    def _writer_loop(self) -> None:
        while not self._closing:
            self._wake.wait(0.5)
            self._wake.clear()
            with self._lock:
                job, self._pending = self._pending, None
                client = self._client
            if job is not None and client is not None:
                self._write_solid(client, *job)

    def flush(self, timeout: float = 1.0) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                idle = self._pending is None
            if idle and self._io_lock.acquire(timeout=max(0.0, end - time.monotonic())):
                self._io_lock.release()
                return
            time.sleep(0.005)

    def _write_solid(self, client, rgb: tuple[int, int, int], throttle_ram: bool = False) -> None:
        with self._io_lock:
            ok = self._write_solid_io(client, rgb, throttle_ram)
        if ok:
            return
        if self._threaded:
            with self._lock:
                if self._client is client:
                    self._drop_client()
        else:
            self._drop_client()

    def _write_solid_io(self, client, rgb: tuple[int, int, int], throttle_ram: bool) -> bool:
        color = _make_rgb_color(*rgb)
        now = time.monotonic()
        allow_ram = (not throttle_ram) or ((now - self._last_ram_push) >= 0.25)
        ram_updated = False
        try:
            for dev in getattr(client, "devices", []):
                dev_name = str(getattr(dev, "name", "")).lower()
                is_ram = "hyperx" in dev_name or "kingston" in dev_name
                if is_ram and not allow_ram:
                    continue
                try:
                    dev.set_color(color, fast=True)
                except TypeError:
                    dev.set_color(color)
                if is_ram:
                    ram_updated = True
            if ram_updated:
                self._last_ram_push = now
        except Exception as exc:
            _LOG.warning("openrgb_apply_failed err=%s", exc)
            return False
        return True

    def _restore_baseline_locked(self) -> None:
        if self._client is None:
            return
        try:
            with self._io_lock:
                self._restore_io(getattr(self._client, "devices", []))
        except Exception as exc:
            _LOG.warning("openrgb_restore_failed err=%s", exc)
            self._drop_client()

    def _restore_io(self, devices) -> None:
        for idx, dev in enumerate(devices):
            if idx < len(self._baseline) and self._baseline[idx]:
                cols = [_make_rgb_color(r, g, b) for r, g, b in self._baseline[idx]]
                if _is_mode_specific(dev):
                    dev.set_color(cols[0])
                else:
                    dev.set_colors(cols)

    def restore_baseline(self) -> None:
        with self._lock:
            self._restore_baseline_locked()

    def on_state_changed(self, state: KittState) -> None:
        with self._lock:
            self._state = state
            if not self._cfg.openrgb_enabled or self._client is None:
                return
            if self._scan_thread is not None:
                return
            if state == KittState.IDLE:
                if self._karr:
                    self._apply_solid_locked(_KARR_RGB)
                elif self._focus:
                    self._apply_solid_locked(hex_to_rgb(self._cfg.focus_rgb_hex))
                elif self._cfg.idle_rgb_mode == "fixed":
                    self._apply_solid_locked(hex_to_rgb(self._cfg.idle_rgb_hex))
                else:
                    self._restore_baseline_locked()
                return
            rgb = _STATE_RGB.get(state)
            if rgb is not None:
                self._apply_solid_locked(rgb)

    def set_focus(self, active: bool) -> None:
        self._focus = bool(active)
        self.on_state_changed(self._state)

    def on_spectrum(self, bands: list[float]) -> None:
        if not bands or not self._party:
            return
        bass = sum(bands[:4]) / max(1, len(bands[:4]))
        mid = sum(bands[4:10]) / max(1, len(bands[4:10]))
        treble = sum(bands[10:]) / max(1, len(bands[10:]))
        with self._lock:
            if bass > self._party_prev_bass + 0.14 and bass > 0.35:
                self._party_hue = (self._party_hue + 0.21) % 1.0
            else:
                self._party_hue = (self._party_hue + 0.008 + 0.025 * (mid + treble)) % 1.0
            self._party_prev_bass = bass
            self._party_bass = bass

    def on_amplitude(self, rms: float) -> None:
        with self._lock:
            if not self._cfg.openrgb_enabled or self._client is None:
                return
            if self._scan_thread is not None:
                return
            if not self._party and self._state not in (KittState.SPEAKING, KittState.LISTENING):
                return
            now = time.monotonic()
            if (now - self._last_amp_push) < self._min_interval:
                return
            self._last_amp_push = now
            level = max(0.0, min(1.0, float(rms)))
            if self._karr:
                r = int(90 + 165 * level)
                g = int(60 + 120 * level)
                b = int(4 + 10 * level)
            elif self._party and self._state not in (KittState.SPEAKING, KittState.LISTENING):
                min_b = max(0.0, min(1.0, float(self._cfg.party_rgb_min_brightness) / 100.0))
                max_b = max(min_b, min(1.0, float(self._cfg.party_rgb_max_brightness) / 100.0))
                energy = max(level, self._party_bass)
                val = min_b + (max_b - min_b) * (energy ** 1.2)
                if self._cfg.party_rgb_mode == "single":
                    br, bg, bb = hex_to_rgb(self._cfg.party_rgb_hex)
                    r, g, b = int(br * val), int(bg * val), int(bb * val)
                else:
                    self._party_hue = (self._party_hue + 0.015 + 0.06 * level) % 1.0
                    fr, fg, fb = colorsys.hsv_to_rgb(self._party_hue, 1.0, val)
                    r, g, b = int(fr * 255), int(fg * 255), int(fb * 255)
            elif self._state == KittState.LISTENING:
                r = int(95 + 140 * level)
                g = int(45 + 75 * level)
                b = int(12 + 22 * level)
            else:
                r = int(85 + 170 * level)
                g = int(12 + 32 * level)
                b = int(16 + 38 * level)
            self._apply_solid_locked((min(255, r), min(255, g), min(255, b)), throttle_ram=True)

    def on_mode(self, name: str, value: float) -> None:
        active = value >= 0.5
        if name == "karr":
            self._karr = active
            self.on_state_changed(self._state)
        elif name == "party":
            self._party = active
            if not active:
                self.on_state_changed(self._state)
        elif name == "turbo" and active:
            threading.Thread(target=self._turbo_flash, daemon=True).start()
        elif name == "scan":
            self.stop_scanner()
            if active:
                self.start_scanner()

    def _turbo_flash(self) -> None:
        for rgb, hold in (((255, 255, 255), 0.09), ((255, 20, 30), 0.12), ((255, 255, 255), 0.09), ((255, 20, 30), 0.5)):
            with self._lock:
                if not self._cfg.openrgb_enabled or self._scan_thread is not None:
                    return
                self._apply_solid_locked(rgb)
            time.sleep(hold)
        self.on_state_changed(self._state)

    def start_scanner(self) -> None:
        if self._client is None or not self._cfg.openrgb_enabled:
            return
        self._scan_stop.clear()
        self._scan_thread = threading.Thread(target=self._scan_loop, daemon=True)
        self._scan_thread.start()

    def stop_scanner(self) -> None:
        thread = self._scan_thread
        if thread is None:
            return
        self._scan_stop.set()
        if thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self._scan_thread = None
        self.on_state_changed(self._state)

    def _scan_loop(self) -> None:
        start = time.monotonic()
        while not self._scan_stop.is_set():
            phase = (time.monotonic() - start) / 1.4 * 2 * 3.141592653589793
            with self._lock:
                if self._client is None:
                    return
                try:
                    with self._io_lock:
                        for dev in getattr(self._client, "devices", []):
                            n = len(getattr(dev, "leds", ())) or len(getattr(dev, "colors", ()))
                            if n <= 0:
                                continue
                            frame = [_make_rgb_color(*c) for c in scanner_frame(n, phase)]
                            if _is_mode_specific(dev):
                                dev.set_color(frame[0], fast=True)
                            else:
                                dev.set_colors(frame, fast=True)
                except Exception as exc:
                    _LOG.warning("openrgb_scan_failed err=%s", exc)
                    self._drop_client()
                    if self._scan_thread is threading.current_thread():
                        self._scan_thread = None
                    return
            self._scan_stop.wait(1.0 / 30.0)

    def close(self) -> None:
        self.stop_scanner()
        writer = self._writer
        self._closing = True
        self._wake.set()
        if writer is not None and writer is not threading.current_thread():
            writer.join(timeout=2.0)
        self._writer = None
        self.restore_baseline()
        with self._lock:
            if self._client is not None:
                try:
                    self._client.disconnect()
                except Exception:
                    pass
                self._client = None
