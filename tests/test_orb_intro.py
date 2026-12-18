from PyQt6.QtCore import QPoint, QRect

from kitt.ui.orb_intro import INTRO_DELAY_MS, INTRO_GLIDE_MS, intro_positions, should_glide


def test_intro_delay_is_three_seconds():
    assert INTRO_DELAY_MS == 3000
    assert 0 < INTRO_GLIDE_MS <= 2000


def test_center_and_top_right_corner():
    center, corner = intro_positions(QRect(0, 0, 1920, 1040), 230, 230, 24)
    assert center == QPoint(845, 405)
    assert corner == QPoint(1920 - 230 - 24, 24)


def test_positions_respect_offset_screen():
    center, corner = intro_positions(QRect(1920, 40, 1280, 960), 200, 200, 24)
    assert center == QPoint(1920 + 540, 40 + 380)
    assert corner == QPoint(1920 + 1280 - 224, 40 + 24)


def test_should_glide_only_when_untouched():
    c = QPoint(10, 10)
    assert should_glide(True, False, False, QPoint(10, 10), c)
    assert not should_glide(False, False, False, c, c)
    assert not should_glide(True, True, False, c, c)
    assert not should_glide(True, False, True, c, c)
    assert not should_glide(True, False, False, QPoint(50, 10), c)
    assert not should_glide(True, False, False, c, None)
