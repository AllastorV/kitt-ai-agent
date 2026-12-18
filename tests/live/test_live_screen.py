import asyncio
import ctypes
import time

import pytest

from kitt.core.screen_control import Win32Input, grab
from kitt.core.verify import ClickCheck
from tests.live.live_kit import only_live

pytestmark = only_live()


RED = (192, 57, 43)
ACCENT = (255, 60, 60)


def _close(pixel, color, tol=40):
    return all(abs(int(a) - b) <= tol for a, b in zip(pixel[:3], color))


def _share(image, color, tol=60):
    pixels = list(image.convert("RGB").getdata())
    return sum(1 for p in pixels if _close(p, color, tol)) / max(1, len(pixels))


def _virtual():
    m = ctypes.windll.user32.GetSystemMetrics
    return m(76), m(77), m(78), m(79)


def test_screenshot_map_points_back_to_physical_pixels(target, tmp_path):
    from PIL import Image

    target.front()
    time.sleep(0.3)
    shot = tmp_path / "shot.png"
    screen_map = grab(shot)
    left, top, width, height = _virtual()
    assert (screen_map.left, screen_map.top) == (left, top)
    image = Image.open(shot)
    assert abs(image.width * screen_map.scale - width) <= 2 and abs(image.height * screen_map.scale - height) <= 2
    x, y = target.center("Kaydet")
    ix, iy = (x - left) / screen_map.scale, (y - top) / screen_map.scale
    assert _close(image.getpixel((round(ix), round(iy))), RED), image.getpixel((round(ix), round(iy)))
    back = screen_map.to_screen(ix, iy)
    assert abs(back[0] - x) <= screen_map.scale + 1 and abs(back[1] - y) <= screen_map.scale + 1


@pytest.mark.asyncio
async def test_click_check_sees_a_change_and_a_dead_click(target):
    check = ClickCheck()
    target.front()
    x, y = target.center("Kaydet")
    before = await check.snap(x, y)
    await asyncio.to_thread(Win32Input().click, x, y)
    assert await check.saw_change(before, x, y)
    sx, sy = target.center("Sabit")
    before = await check.snap(sx, sy)
    await asyncio.to_thread(Win32Input().click, sx, sy)
    assert not await check.saw_change(before, sx, sy)


def _pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)


@pytest.fixture
def overlay():
    from PyQt6.QtWidgets import QApplication

    from kitt.ui.control_overlay import ControlOverlay

    app = QApplication.instance() or QApplication([])
    widget = ControlOverlay()
    yield app, widget
    widget.set_state(False, "kitt")
    widget.set_marks([])
    _pump(app, 1.0)
    widget.close()
    _pump(app, 0.2)


def _region(rect, ratio):
    left, top = rect[0], rect[1]
    pad = round(2 * ratio)
    return left - pad, top - pad, left + round(18 * ratio), top + round(18 * ratio)


def test_overlay_frame_and_badges_hide_from_capture_but_draw_on_the_control(target, overlay):
    from PIL import ImageGrab

    app, widget = overlay
    target.front()
    rect = target.geom("Sil")
    ratio = float(target.last("dpr ").split()[-1])
    widget.set_state(True, "kitt")
    widget.set_marks([(1, rect)])
    _pump(app, 1.0)
    assert widget.isVisible()
    assert widget.excluded, "SetWindowDisplayAffinity başarısız; Windows 10 2004 ve üstü gerekir"
    hidden = ImageGrab.grab(bbox=_region(rect, ratio), all_screens=True)
    assert _share(hidden, ACCENT) < 0.05, "rozet ekran görüntüsünde görünüyor"
    left, top, _, height = _virtual()
    strip = (left, top + height // 3, left + 3, top + height // 3 + 200)
    assert _share(ImageGrab.grab(bbox=strip, all_screens=True), ACCENT) < 0.5, "çerçeve ekran görüntüsünde görünüyor"
    ctypes.windll.user32.SetWindowDisplayAffinity(int(widget.winId()), 0)
    widget.update()
    _pump(app, 0.8)
    try:
        shown = ImageGrab.grab(bbox=_region(rect, ratio), all_screens=True)
        assert _share(shown, ACCENT) > 0.3, "rozet kontrolün üstüne çizilmedi; DPI eşlemesi kaymış olabilir"
        assert _share(ImageGrab.grab(bbox=strip, all_screens=True), ACCENT, 80) > 0.5, "çerçeve çizilmedi"
    finally:
        ctypes.windll.user32.SetWindowDisplayAffinity(int(widget.winId()), 0x11)
