from __future__ import annotations

from kitt.ui.bounce import Bouncer

BOUNDS = (0.0, 0.0, 1000.0, 600.0)
SIZE = (200.0, 200.0)


def test_moves_diagonally_without_hitting() -> None:
    b = Bouncer(speed=100.0, angle_deg=45.0)
    b.reset(400, 200)
    x, y, hit = b.step(0.1, SIZE, BOUNDS)
    assert not hit and x == 407 and y == 207


def test_bounces_off_right_and_bottom_edges() -> None:
    b = Bouncer(speed=100.0, angle_deg=45.0)
    b.reset(795, 395)
    x, y, hit = b.step(0.1, SIZE, BOUNDS)
    assert hit and b.vx < 0 and b.vy < 0
    assert x <= 800 and y <= 400


def test_bounces_off_left_and_top_edges() -> None:
    b = Bouncer(speed=100.0, angle_deg=45.0)
    b.vx, b.vy = -b.vx, -b.vy
    b.reset(3, 3)
    x, y, hit = b.step(0.1, SIZE, BOUNDS)
    assert hit and b.vx > 0 and b.vy > 0 and x >= 0 and y >= 0


def test_stays_on_screen_for_a_long_run() -> None:
    b = Bouncer(speed=900.0)
    b.reset(100, 100)
    for _ in range(5000):
        x, y, _ = b.step(0.016, SIZE, (-1920.0, 0.0, 0.0, 1040.0))
        assert -1920 <= x <= -200 and 0 <= y <= 840
    assert b.bounces > 10


def test_window_larger_than_screen_is_pinned() -> None:
    b = Bouncer()
    b.reset(0, 0)
    x, y, _ = b.step(0.1, (300.0, 300.0), (0.0, 0.0, 200.0, 200.0))
    assert (x, y) == (0, 0)
