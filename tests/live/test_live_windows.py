import ctypes

import pytest

from kitt.core.windows import Win32Windows, WindowControl, grid_rects, snap_rect
from tests.live.live_kit import only_live, wait_until, window_rect

pytestmark = only_live()


TOL = 2


def _same(hwnd, rect):
    x, y, w, h = rect
    want = (x, y, x + w, y + h)
    return wait_until(lambda: all(abs(a - b) <= TOL for a, b in zip(window_rect(hwnd), want)), 2.0)


@pytest.fixture
def three(launch):
    return [launch(f"KITT Test {c}", 100 + i * 60, 100 + i * 60) for i, c in enumerate("ABC")]


def test_list_and_focus_real_windows(three):
    control = WindowControl(Win32Windows())
    ok, msg = control.run("window_list", "")
    titles = {w.title for w in Win32Windows().list_windows()}
    assert ok and msg.startswith("Açık pencereler") and all(t.title in titles for t in three)
    ok, _ = control.run("window_focus", "KITT Test A")
    assert ok and wait_until(lambda: ctypes.windll.user32.GetForegroundWindow() == three[0].hwnd, 3.0)
    assert Win32Windows().foreground().title == "KITT Test A"


def test_grid_places_named_windows_evenly(three):
    backend = Win32Windows()
    ok, msg = WindowControl(backend).run("window_grid", "KITT Test A, KITT Test B, KITT Test C")
    assert ok, msg
    rects = grid_rects(backend.work_area(three[0].hwnd), 3)
    for target, rect in zip(three, rects):
        assert _same(target.hwnd, rect), (target.title, window_rect(target.hwnd), rect)


def test_pair_puts_one_left_and_one_right(three):
    backend = Win32Windows()
    ok, msg = WindowControl(backend).run("window_pair", "KITT Test C | KITT Test A")
    assert ok, msg
    area = backend.work_area(three[2].hwnd)
    assert _same(three[2].hwnd, snap_rect(area, "left"))
    assert _same(three[0].hwnd, snap_rect(area, "right"))


def test_snap_minimize_maximize_and_close(three):
    user32 = ctypes.windll.user32
    control = WindowControl(Win32Windows())
    assert control.run("window_snap", "KITT Test B sag")[0]
    assert _same(three[1].hwnd, snap_rect(Win32Windows().work_area(three[1].hwnd), "right"))
    assert control.run("window_min", "KITT Test B")[0]
    assert wait_until(lambda: user32.IsIconic(three[1].hwnd), 2.0)
    assert control.run("window_max", "KITT Test B")[0]
    assert wait_until(lambda: user32.IsZoomed(three[1].hwnd), 2.0)
    assert control.run("window_close", "KITT Test C")[0]
    assert wait_until(lambda: three[2].proc.poll() is not None, 5.0)
