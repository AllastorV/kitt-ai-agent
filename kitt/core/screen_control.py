from __future__ import annotations

import asyncio
import ctypes
import re
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable

from kitt.core.i18n import t

SCREEN_ACTIONS = frozenset({"screen_look", "screenshot_save", "mouse_click", "type_text", "key_combo", "scroll"})
INPUT_ACTIONS = frozenset({"mouse_click", "type_text", "key_combo", "scroll"})
SCROLL_DIRECTIONS = ("up", "down", "left", "right")
WHEEL_STEP = 120
WHEEL_NOTCHES = 3
ALLOW_WINDOW_S = 300.0

_VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "del": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "plus": 0xBB, "minus": 0xBD,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


@dataclass(frozen=True)
class ScreenMap:
    scale: float
    left: int
    top: int

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        return round(x * self.scale) + self.left, round(y * self.scale) + self.top


class ScreenConsent:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._until = 0.0

    def allowed(self) -> bool:
        return self._clock() < self._until

    def grant(self, answer: str) -> bool:
        if answer == "five":
            self._until = self._clock() + ALLOW_WINDOW_S
            return True
        return answer == "once"

    def revoke(self) -> None:
        self._until = 0.0


def virtual_origin() -> tuple[int, int]:
    try:
        user32 = ctypes.windll.user32
        return user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    except Exception:
        return 0, 0


LOOK_WIDTH = 1920
SEND_WIDTH = 1280


def is_jpeg(path: Path) -> bool:
    return path.suffix.lower() in (".jpg", ".jpeg")


def grab(out: Path, max_width: int | None = None) -> ScreenMap:
    from PIL import ImageGrab

    image = ImageGrab.grab(all_screens=True)
    jpeg = is_jpeg(out)
    max_width = max_width or (SEND_WIDTH if jpeg else LOOK_WIDTH)
    scale = 1.0
    if image.width > max_width:
        scale = image.width / max_width
        image = image.resize((max_width, round(image.height / scale)))
    if jpeg:
        image.convert("RGB").save(out, "JPEG", quality=80)
    else:
        image.save(out, "PNG")
    left, top = virtual_origin()
    return ScreenMap(scale, left, top)


def temp_shot_path(suffix: str = ".png") -> Path:
    return Path(tempfile.gettempdir()) / f"kitt_look_{datetime.now():%Y%m%d_%H%M%S_%f}{suffix}"


def screenshots_dir() -> Path:
    base = Path.home() / "Pictures" / "Screenshots" / "KITT"
    base.mkdir(parents=True, exist_ok=True)
    return base


def parse_point(arg: str) -> tuple[float, float]:
    nums = re.findall(r"-?\d+(?:\.\d+)?", arg or "")
    if len(nums) != 2:
        raise ValueError(arg)
    return float(nums[0]), float(nums[1])


def parse_combo(arg: str) -> list[int]:
    keys = [k.strip().lower() for k in re.split(r"[+\s]+", arg or "") if k.strip()]
    codes = []
    for key in keys:
        if key in _VK:
            codes.append(_VK[key])
        elif len(key) == 1 and key.isalnum():
            codes.append(ord(key.upper()))
        else:
            raise ValueError(key)
    if not codes or len(codes) > 4:
        raise ValueError(arg)
    return codes


class Win32Input:
    def __init__(self, stop: Callable[[], bool] = lambda: False) -> None:
        self._stop = stop

    def click(self, x: int, y: int) -> None:
        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        back = self._cursor()
        user32.SetCursorPos(x, y)
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        user32.mouse_event(0x0004, 0, 0, 0, 0)
        if back is not None:
            user32.SetCursorPos(*back)

    def scroll(self, direction: str) -> None:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        back = self._cursor()
        rect = wintypes.RECT()
        hwnd = user32.GetForegroundWindow()
        if hwnd and user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            user32.SetCursorPos((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        amount = WHEEL_STEP * WHEEL_NOTCHES
        if direction in ("left", "right"):
            user32.mouse_event(0x1000, 0, 0, amount if direction == "right" else -amount, 0)
        else:
            user32.mouse_event(0x0800, 0, 0, amount if direction == "up" else -amount, 0)
        if back is not None:
            user32.SetCursorPos(*back)

    @staticmethod
    def _cursor() -> tuple[int, int] | None:
        from ctypes import wintypes

        point = wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
            return point.x, point.y
        return None

    def keys(self, codes: list[int]) -> None:
        user32 = ctypes.windll.user32
        for code in codes:
            user32.keybd_event(code, 0, 0, 0)
        for code in reversed(codes):
            user32.keybd_event(code, 0, 2, 0)

    def type_text(self, text: str) -> None:
        for ch in text:
            if self._stop():
                return
            self._send_unicode(ord(ch))

    def _send_unicode(self, code: int) -> None:
        from ctypes import wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class INPUT(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        if code > 0xFFFF:
            time.sleep(0.02)
        units = [code] if code <= 0xFFFF else [0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)]
        events = []
        for unit in units:
            ev = INPUT(type=1)
            ev.ki = KEYBDINPUT(0, unit, 0x0004, 0, 0)
            events.append(ev)
        for unit in units:
            ev = INPUT(type=1)
            ev.ki = KEYBDINPUT(0, unit, 0x0004 | 0x0002, 0, 0)
            events.append(ev)
        arr = (INPUT * len(events))(*events)
        ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))
        if code > 0xFFFF:
            time.sleep(0.02)


class ScreenControl:
    def __init__(
        self,
        ask_consent: Callable[[], Awaitable[str]],
        on_look: Callable[[Path, str], Awaitable[str]],
        grab_fn: Callable[[Path], ScreenMap] = grab,
        save_dir: Callable[[], Path] = screenshots_dir,
        input_backend: Win32Input | None = None,
        capture_guard: Callable[[bool], None] = lambda hidden: None,
        on_point: Callable[[int, int], None] = lambda x, y: None,
        point_delay: float = 0.0,
    ) -> None:
        self.consent = ScreenConsent()
        self._ask = ask_consent
        self._on_look = on_look
        self._grab = grab_fn
        self._save_dir = save_dir
        self._input = input_backend
        self._guard = capture_guard
        self._map: ScreenMap | None = None
        self._on_point = on_point
        self._point_delay = point_delay

    async def consented(self) -> bool:
        if self.consent.allowed():
            return True
        try:
            answer = await self._ask()
        except Exception:
            answer = "no"
        return self.consent.grant(answer)

    async def look(self, question: str) -> tuple[bool, str]:
        if not await self.consented():
            return False, t("Ekrana bakma izni verilmedi.")
        path = temp_shot_path()
        try:
            self._map = await asyncio.to_thread(self._capture, path)
            answer = await self._on_look(path, question or t("Ekrana bak; ne gördüğünü ve dikkat etmem gereken bir şey varsa kısaca söyle."))
        finally:
            path.unlink(missing_ok=True)
        return True, answer

    async def snapshot(self) -> bytes | None:
        if not await self.consented():
            return None
        path = temp_shot_path(".jpg")
        try:
            self._map = await asyncio.to_thread(self._capture, path)
            return path.read_bytes()
        finally:
            path.unlink(missing_ok=True)

    def save(self) -> tuple[bool, str]:
        target = self._save_dir() / f"ekran_{datetime.now():%Y%m%d_%H%M%S}.png"
        self._capture(target)
        return True, t("Ekran görüntüsü kaydedildi: {name}", name=target.name)

    def _capture(self, path: Path) -> ScreenMap:
        self._guard(True)
        try:
            return self._grab(path)
        finally:
            self._guard(False)

    def describe_input(self, action: str, arg: str) -> str:
        if action == "mouse_click":
            return t("ekranda {point} noktasına tıklamak", point=arg.strip())
        if action == "type_text":
            return t("şu metni yazmak: {text}", text=arg[:80])
        if action == "scroll":
            return t("ekranı kaydırmak")
        return t("{keys} tuşlarına basmak", keys=arg.strip())

    def validate_input(self, action: str, arg: str) -> str:
        try:
            if action == "mouse_click":
                if self._map is None:
                    return t("Tıklamadan önce ekrana bakmam gerekiyor.")
                parse_point(arg)
            elif action == "key_combo":
                parse_combo(arg)
            elif action == "scroll":
                if (arg or "down").strip().lower() not in SCROLL_DIRECTIONS:
                    return t("Bu girdiyi anlayamadım.")
            elif not arg:
                return t("Yazılacak metin boş.")
        except ValueError:
            return t("Bu girdiyi anlayamadım.")
        return ""

    def point_of(self, arg: str) -> tuple[int, int] | None:
        if self._map is None:
            return None
        try:
            return self._map.to_screen(*parse_point(arg))
        except ValueError:
            return None

    def click_at(self, x: int, y: int) -> None:
        backend = self._input or Win32Input()
        try:
            self._on_point(x, y)
        except Exception:
            pass
        if self._point_delay:
            time.sleep(self._point_delay)
        backend.click(x, y)

    def run_input(self, action: str, arg: str) -> tuple[bool, str]:
        backend = self._input or Win32Input()
        if action == "mouse_click":
            self.click_at(*self._map.to_screen(*parse_point(arg)))
        elif action == "scroll":
            backend.scroll((arg or "down").strip().lower())
        elif action == "key_combo":
            backend.keys(parse_combo(arg))
        else:
            backend.type_text(arg)
        return True, ""
