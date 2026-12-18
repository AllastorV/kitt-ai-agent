import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

LIVE = sys.platform == "win32" and os.environ.get("KITT_LIVE") == "1"
HERE = Path(__file__).parent


def want(name: str) -> bool:
    return name in {p.strip() for p in os.environ.get("KITT_LIVE_APPS", "").split(",") if p.strip()}


def interactive() -> bool:
    return os.environ.get("KITT_LIVE_INTERACTIVE") == "1"


def online() -> bool:
    return os.environ.get("KITT_LIVE_NET", "1") == "1"


if LIVE:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()


def wait_until(check, timeout: float = 5.0, step: float = 0.05):
    end = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() >= end:
            return value
        time.sleep(step)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    from ctypes import wintypes

    rect = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def window_dpi(hwnd: int) -> int:
    try:
        return int(ctypes.windll.user32.GetDpiForWindow(hwnd))
    except Exception:
        return 96


def bring_front(hwnd: int) -> bool:
    from kitt.core.windows import Win32Windows

    Win32Windows().focus(hwnd)
    return bool(wait_until(lambda: ctypes.windll.user32.GetForegroundWindow() == hwnd, 3.0))


class Target:
    def __init__(self, title: str, log: Path, proc: subprocess.Popen) -> None:
        self.title = title
        self.log = log
        self.proc = proc
        self.hwnd = 0

    def lines(self) -> list[str]:
        try:
            return self.log.read_text("utf-8").splitlines()
        except OSError:
            return []

    def saw(self, line: str, timeout: float = 4.0) -> bool:
        return bool(wait_until(lambda: line in self.lines(), timeout))

    def last(self, prefix: str) -> str:
        hits = [x for x in self.lines() if x.startswith(prefix)]
        return hits[-1] if hits else ""

    def geom(self, name: str) -> tuple[int, int, int, int]:
        raw = self.last(f"geom {name} ")
        nums = raw.split()[-4:]
        return tuple(int(n) for n in nums)

    def center(self, name: str) -> tuple[int, int]:
        left, top, right, bottom = self.geom(name)
        return (left + right) // 2, (top + bottom) // 2

    def front(self) -> bool:
        return bring_front(self.hwnd)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def make_clip(path: Path, seconds: float = 7.0, quiet: tuple[float, float] = (2.0, 5.0), color: str = "testsrc") -> Path:
    from kitt.core.media import ffmpeg

    a, b = quiet
    audio = f"aevalsrc=if(between(t\\,{a}\\,{b})\\,0\\,0.6*sin(2*PI*440*t)):s=44100:d={seconds}"
    video = f"{color}=size=640x360:rate=25:duration={seconds}"
    subprocess.run(
        [ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", video, "-f", "lavfi", "-i", audio,
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True, timeout=120,
    )
    return path


def only_live():
    import pytest

    return pytest.mark.skipif(not LIVE, reason="canlı testler yalnız Windows'ta KITT_LIVE=1 ile çalışır")
