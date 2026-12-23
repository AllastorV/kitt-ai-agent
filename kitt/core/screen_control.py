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

INPUT_ACTIONS = frozenset({
    "mouse_click", "mouse_double_click", "mouse_right_click", "mouse_hover", "mouse_drag",
    "type_text", "paste_text", "key_combo", "scroll",
})
SCREEN_ACTIONS = INPUT_ACTIONS | frozenset({"screen_look", "screenshot_save", "screen_label"})
SCROLL_DIRECTIONS = ("up", "down", "left", "right")
WHEEL_STEP = 120
WHEEL_NOTCHES = 3
MAX_WHEEL_NOTCHES = 15
ALLOW_WINDOW_S = 300.0
_SMALL_WORDS = frozenset({"small", "bit", "little", "biraz", "az"})
_EXTENDED_VK = frozenset({0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E})

_VK = {
    "ctrl": 0x11, "control": 0x11, "primary": 0x11, "cmd": 0x11, "command": 0x11,
    "shift": 0x10, "alt": 0x12, "win": 0x5B, "meta": 0x5B, "super": 0x5B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "del": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "plus": 0xBB, "=": 0xBB, "equal": 0xBB, "equals": 0xBB,
    "minus": 0xBD, "-": 0xBD, "dash": 0xBD,
    ",": 0xBC, "comma": 0xBC, ".": 0xBE, "period": 0xBE, "dot": 0xBE,
    "/": 0xBF, "slash": 0xBF, "[": 0xDB, "]": 0xDD,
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

    scale = save_shot(ImageGrab.grab(all_screens=True), out, max_width)
    left, top = virtual_origin()
    return ScreenMap(scale, left, top)


def save_shot(image, out: Path, max_width: int | None = None) -> float:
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
    return scale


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


def parse_drag(arg: str) -> tuple[tuple[float, float], tuple[float, float]]:
    nums = re.findall(r"-?\d+(?:\.\d+)?", arg or "")
    if len(nums) != 4:
        raise ValueError(arg)
    return (float(nums[0]), float(nums[1])), (float(nums[2]), float(nums[3]))


def parse_scroll(arg: str) -> tuple[str, int]:
    parts = (arg or "down").strip().lower().split()
    if not parts or parts[0] not in SCROLL_DIRECTIONS:
        raise ValueError(arg)
    direction = parts[0]
    if len(parts) == 1:
        return direction, WHEEL_NOTCHES
    if len(parts) > 2:
        raise ValueError(arg)
    amount = parts[1]
    if amount in _SMALL_WORDS:
        return direction, 1
    if amount.isdigit():
        value = int(amount)
        if 1 <= value <= MAX_WHEEL_NOTCHES:
            return direction, value
    raise ValueError(arg)


def parse_combo(arg: str) -> list[int]:
    keys = [k.strip().lower() for k in re.split(r"[+\s]+", arg or "") if k.strip()]
    codes = []
    for key in keys:
        if key in _VK:
            codes.append(_VK[key])
        elif len(key) == 1 and key.isascii() and key.isalnum():
            codes.append(ord(key.upper()))
        else:
            raise ValueError(key)
    if not codes or len(codes) > 4:
        raise ValueError(arg)
    return codes


class Win32Input:
    def __init__(self, stop: Callable[[], bool] = lambda: False) -> None:
        self._stop = stop

    def _pin(self, x: int, y: int) -> None:
        from ctypes import wintypes

        rect = wintypes.RECT(x, y, x + 1, y + 1)
        ctypes.windll.user32.ClipCursor(ctypes.byref(rect))

    def _unpin(self) -> None:
        ctypes.windll.user32.ClipCursor(None)

    def _button_click(self, x: int | None, y: int | None, down: int, up: int, count: int = 1) -> None:
        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        back = self._cursor() if x is not None and y is not None else None
        if x is not None and y is not None:
            user32.SetCursorPos(x, y)
            self._pin(x, y)
        try:
            for i in range(count):
                user32.mouse_event(down, 0, 0, 0, 0)
                user32.mouse_event(up, 0, 0, 0, 0)
                if i + 1 < count:
                    time.sleep(0.05)
        finally:
            if x is not None and y is not None:
                self._unpin()
                if back is not None:
                    user32.SetCursorPos(*back)

    def click(self, x: int | None = None, y: int | None = None) -> None:
        self._button_click(x, y, 0x0002, 0x0004, 1)

    def double_click(self, x: int | None = None, y: int | None = None) -> None:
        self._button_click(x, y, 0x0002, 0x0004, 2)

    def right_click(self, x: int | None = None, y: int | None = None) -> None:
        self._button_click(x, y, 0x0008, 0x0010, 1)

    def hover(self, x: int, y: int) -> None:
        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        user32.SetCursorPos(x, y)

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 12) -> None:
        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        back = self._cursor()
        user32.SetCursorPos(x1, y1)
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        try:
            for i in range(1, max(1, steps) + 1):
                if self._stop():
                    break
                nx = round(x1 + (x2 - x1) * i / steps)
                ny = round(y1 + (y2 - y1) * i / steps)
                user32.SetCursorPos(nx, ny)
                time.sleep(0.01)
        finally:
            user32.mouse_event(0x0004, 0, 0, 0, 0)
            if back is not None:
                user32.SetCursorPos(*back)

    def scroll(self, direction: str, notches: int = WHEEL_NOTCHES) -> None:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        back = self._cursor()
        rect = wintypes.RECT()
        hwnd = user32.GetForegroundWindow()
        if hwnd and user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            user32.SetCursorPos((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        amount = WHEEL_STEP * max(1, min(MAX_WHEEL_NOTCHES, notches))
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
            flags = 0x0001 if code in _EXTENDED_VK else 0
            user32.keybd_event(code, 0, flags, 0)
        for code in reversed(codes):
            flags = (0x0001 if code in _EXTENDED_VK else 0) | 0x0002
            user32.keybd_event(code, 0, flags, 0)

    @staticmethod
    def _read_clipboard() -> tuple[bool, str | None]:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.GetClipboardData.restype = ctypes.c_void_p
        if not user32.OpenClipboard(None):
            return False, None
        try:
            if not user32.IsClipboardFormatAvailable(13):
                return True, None
            handle = user32.GetClipboardData(13)
            if not handle:
                return True, None
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return False, None
            try:
                return True, ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

    @staticmethod
    def _write_clipboard(text: str | None) -> bool:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            if text is None:
                return True
            data = (text + "\x00").encode("utf-16-le")
            handle = kernel32.GlobalAlloc(0x0002, len(data))
            if not handle:
                return False
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                kernel32.GlobalFree(handle)
                return False
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(handle)
            if not user32.SetClipboardData(13, handle):
                kernel32.GlobalFree(handle)
                return False
            return True
        finally:
            user32.CloseClipboard()

    def paste_text(self, text: str) -> None:
        ok, previous = self._read_clipboard()
        if not ok:
            self.type_text(text)
            return
        if not self._write_clipboard(text):
            self.type_text(text)
            return
        try:
            self.keys(parse_combo("ctrl+v"))
            time.sleep(0.08)
        finally:
            ok_now, current = self._read_clipboard()
            if ok_now and current == text:
                self._write_clipboard(previous)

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
        on_label: Callable[[str], None] = lambda text: None,
        own=None,
    ) -> None:
        self.own = own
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
        self._on_label = on_label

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
        if self.own is not None and self.own.leased():
            image, hwnd = self.own.capture()
            return self.own.window_map(hwnd, save_shot(image, path))
        self._guard(True)
        try:
            return self._grab(path)
        finally:
            self._guard(False)

    def describe_input(self, action: str, arg: str) -> str:
        if action == "mouse_click":
            return t("ekranda {point} noktasına tıklamak", point=arg.strip())
        if action == "mouse_double_click":
            return t("ekranda {point} noktasına çift tıklamak", point=arg.strip()) if arg.strip() else t("çift tıklamak")
        if action == "mouse_right_click":
            return t("ekranda {point} noktasına sağ tıklamak", point=arg.strip()) if arg.strip() else t("sağ tıklamak")
        if action == "mouse_hover":
            return t("imleci {point} noktasına götürmek", point=arg.strip())
        if action == "mouse_drag":
            return t("ekranda sürüklemek: {span}", span=arg.strip())
        if action in ("type_text", "paste_text"):
            return t("şu metni yazmak: {text}", text=arg[:80])
        if action == "scroll":
            return t("ekranı kaydırmak")
        if action == "screen_label":
            return t("ekranda etiket göstermek")
        return t("{keys} tuşlarına basmak", keys=arg.strip())

    def validate_input(self, action: str, arg: str) -> str:
        try:
            if action in ("mouse_click", "mouse_hover"):
                if self._map is None:
                    return t("Tıklamadan önce ekrana bakmam gerekiyor.")
                parse_point(arg)
            elif action in ("mouse_double_click", "mouse_right_click"):
                if arg.strip():
                    if self._map is None:
                        return t("Tıklamadan önce ekrana bakmam gerekiyor.")
                    parse_point(arg)
            elif action == "mouse_drag":
                if self._map is None:
                    return t("Tıklamadan önce ekrana bakmam gerekiyor.")
                parse_drag(arg)
            elif action == "key_combo":
                parse_combo(arg)
            elif action == "scroll":
                parse_scroll(arg)
            elif not arg:
                return t("Yazılacak metin boş.")
        except ValueError:
            return t("Bu girdiyi anlayamadım.")
        return ""

    def point_of(self, arg: str) -> tuple[int, int] | None:
        if self._map is None or not (arg or "").strip():
            return None
        try:
            return self._map.to_screen(*parse_point(arg))
        except ValueError:
            return None

    @property
    def map_window(self) -> int:
        return getattr(self._map, "handle", 0)

    def _backend(self):
        if self.own is not None and self.own.enabled():
            return self.own
        return self._input or Win32Input()

    def point_at(self, x: int, y: int) -> None:
        try:
            self._on_point(x, y)
        except Exception:
            pass

    def show_label(self, text: str) -> tuple[bool, str]:
        cleaned = (text or "").strip()
        if not cleaned:
            return False, t("Etiket metni boş.")
        try:
            self._on_label(cleaned)
        except Exception:
            pass
        return True, ""

    def click_at(self, x: int, y: int) -> None:
        backend = self._backend()
        self.point_at(x, y)
        if self._point_delay:
            time.sleep(self._point_delay)
        backend.click(x, y)

    def run_input(self, action: str, arg: str) -> tuple[bool, str]:
        backend = self._backend()
        if action == "mouse_click":
            self.click_at(*self._map.to_screen(*parse_point(arg)))
        elif action == "mouse_double_click":
            if arg.strip():
                pt = self._map.to_screen(*parse_point(arg))
                self.point_at(*pt)
                if self._point_delay:
                    time.sleep(self._point_delay)
                backend.double_click(*pt)
            else:
                backend.double_click()
        elif action == "mouse_right_click":
            if arg.strip():
                pt = self._map.to_screen(*parse_point(arg))
                self.point_at(*pt)
                if self._point_delay:
                    time.sleep(self._point_delay)
                backend.right_click(*pt)
            else:
                backend.right_click()
        elif action == "mouse_hover":
            pt = self._map.to_screen(*parse_point(arg))
            self.point_at(*pt)
            backend.hover(*pt)
        elif action == "mouse_drag":
            p1, p2 = parse_drag(arg)
            s1, s2 = self._map.to_screen(*p1), self._map.to_screen(*p2)
            self.point_at(*s1)
            backend.drag(*s1, *s2)
        elif action == "scroll":
            direction, notches = parse_scroll(arg)
            try:
                backend.scroll(direction, notches)
            except TypeError:
                backend.scroll(direction)
        elif action == "key_combo":
            backend.keys(parse_combo(arg))
        elif action == "paste_text":
            if hasattr(backend, "paste_text"):
                backend.paste_text(arg)
            else:
                backend.type_text(arg)
        elif action == "screen_label":
            return self.show_label(arg)
        else:
            backend.type_text(arg)
        return True, ""
