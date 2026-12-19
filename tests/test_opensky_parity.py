import asyncio
from pathlib import Path

import pytest

from kitt.core.badges import BadgeBoard, spread
from kitt.core.quick_commands import QuickCommands
from kitt.core.screen_control import (
    ScreenControl,
    ScreenMap,
    parse_combo,
    parse_drag,
    parse_scroll,
)
from kitt.core.step_labels import step_label
from kitt.core.ui_tree import Control, UiReader
from tests.test_pc_control import make_assistant


class FakeInput:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def click(self, x=None, y=None):
        self.calls.append(("click", x, y))

    def double_click(self, x=None, y=None):
        self.calls.append(("double_click", x, y))

    def right_click(self, x=None, y=None):
        self.calls.append(("right_click", x, y))

    def hover(self, x, y):
        self.calls.append(("hover", x, y))

    def drag(self, x1, y1, x2, y2):
        self.calls.append(("drag", x1, y1, x2, y2))

    def scroll(self, direction, notches=3):
        self.calls.append(("scroll", direction, notches))

    def keys(self, codes):
        self.calls.append(("keys", list(codes)))

    def type_text(self, text):
        self.calls.append(("type", text))

    def paste_text(self, text):
        self.calls.append(("paste", text))


class FakeTree:
    def __init__(self, controls):
        self._controls = controls

    def controls(self):
        return list(self._controls)

    def invoke(self, control):
        return False

    def name_at(self, x, y):
        return ""

    def window(self):
        return 1


def test_parse_combo_extended_and_punctuation_keys():
    assert parse_combo("primary+l") == [0x11, ord("L")]
    assert parse_combo("ctrl+=") == [0x11, 0xBB]
    assert parse_combo("ctrl+-") == [0x11, 0xBD]
    assert parse_combo("ctrl+shift+left") == [0x11, 0x10, 0x25]
    assert parse_combo("shift+home") == [0x10, 0x24]
    assert parse_combo("alt+[") == [0x12, 0xDB]
    assert parse_combo("alt+]") == [0x12, 0xDD]


def test_parse_drag_and_scroll_variants():
    assert parse_drag("10, 20 -> 300, 400") == ((10.0, 20.0), (300.0, 400.0))
    with pytest.raises(ValueError):
        parse_drag("10, 20")
    assert parse_scroll("down") == ("down", 3)
    assert parse_scroll("up small") == ("up", 1)
    assert parse_scroll("down 5") == ("down", 5)
    with pytest.raises(ValueError):
        parse_scroll("down 99")


def test_quick_commands_browser_text_mouse_point_and_label():
    quick = QuickCommands()
    assert quick.match("adres çubuğu").steps == [("key_combo", "ctrl+l")]
    assert quick.match("address bar").steps == [("key_combo", "ctrl+l")]
    assert quick.match("sayfada ara").steps == [("key_combo", "ctrl+f")]
    assert quick.match("find on page").steps == [("key_combo", "ctrl+f")]
    assert quick.match("son sekme").steps == [("key_combo", "ctrl+9")]
    assert quick.match("switch to tab 3").steps == [("key_combo", "ctrl+3")]
    assert quick.match("sekme 4").steps == [("key_combo", "ctrl+4")]
    assert quick.match("uygulama değiştir").steps == [("key_combo", "alt+tab")]
    assert quick.match("satır başı").steps == [("key_combo", "home")]
    assert quick.match("end of line").steps == [("key_combo", "end")]
    assert quick.match("satır başına kadar seç").steps == [("key_combo", "shift+home")]
    assert quick.match("select to the end of the line").steps == [("key_combo", "shift+end")]
    assert quick.match("önceki kelimeyi seç").steps == [("key_combo", "ctrl+shift+left")]
    assert quick.match("select next word").steps == [("key_combo", "ctrl+shift+right")]
    assert quick.match("kalın yap").steps == [("key_combo", "ctrl+b")]
    assert quick.match("italicize the selection").steps == [("key_combo", "ctrl+i")]
    assert quick.match("altını çiz").steps == [("key_combo", "ctrl+u")]
    assert quick.match("çift tıkla").steps == [("mouse_double_click", "")]
    assert quick.match("right click").steps == [("mouse_right_click", "")]
    assert quick.match("biraz aşağı kaydır").steps == [("scroll", "down 1")]
    assert quick.match("scroll up a bit").steps == [("scroll", "up 1")]
    assert quick.match("5 tık aşağı kaydır").steps == [("scroll", "down 5")]
    assert quick.match("scroll down 4").steps == [("scroll", "down 4")]
    assert quick.match("etiket Buraya bak").steps == [("screen_label", "Buraya bak")]
    assert quick.match("label Look here").steps == [("screen_label", "Look here")]
    hit = quick.match("Kaydet butonunu göster")
    assert hit.steps == [("ui_point", "kaydet butonunu")] and hit.fallback
    hit2 = quick.match("point to the Search button")
    assert hit2.steps == [("ui_point", "search button")] and hit2.fallback


def test_screen_control_mouse_variants_paste_and_label():
    fake = FakeInput()
    points = []
    labels = []
    ctrl = ScreenControl(
        lambda: asyncio.sleep(0, "once"),
        lambda p, q: asyncio.sleep(0, ""),
        input_backend=fake,
        on_point=lambda x, y: points.append((x, y)),
        on_label=labels.append,
    )
    ctrl._map = ScreenMap(2.0, 10, 20)
    assert ctrl.validate_input("mouse_double_click", "") == ""
    assert ctrl.validate_input("mouse_right_click", "50, 60") == ""
    assert ctrl.validate_input("mouse_hover", "50, 60") == ""
    assert ctrl.validate_input("mouse_drag", "10, 20 -> 30, 40") == ""
    assert ctrl.validate_input("paste_text", "merhaba") == ""
    assert ctrl.validate_input("screen_label", "Test") == ""
    assert ctrl.run_input("mouse_double_click", "") == (True, "")
    assert ctrl.run_input("mouse_right_click", "50, 60") == (True, "")
    assert ctrl.run_input("mouse_hover", "50, 60") == (True, "")
    assert ctrl.run_input("mouse_drag", "10, 20 -> 30, 40") == (True, "")
    assert ctrl.run_input("scroll", "down 5") == (True, "")
    assert ctrl.run_input("paste_text", "uzun metin") == (True, "")
    assert ctrl.run_input("screen_label", "Buraya bak") == (True, "")
    assert ("double_click", None, None) in fake.calls
    assert ("right_click", 110, 140) in fake.calls
    assert ("hover", 110, 140) in fake.calls
    assert ("drag", 30, 60, 70, 100) in fake.calls
    assert ("scroll", "down", 5) in fake.calls
    assert ("paste", "uzun metin") in fake.calls
    assert labels == ["Buraya bak"]
    assert (110, 140) in points


@pytest.mark.asyncio
async def test_assistant_ui_point_and_screen_label_run_without_confirm(tmp_path):
    points = []
    labels = []
    screen = ScreenControl(
        lambda: asyncio.sleep(0, "no"),
        lambda p, q: asyncio.sleep(0, ""),
        input_backend=FakeInput(),
        on_point=lambda x, y: points.append((x, y)),
        on_label=labels.append,
    )
    asst, _, _, _ = make_assistant(tmp_path, screen=screen)
    asst.ui = UiReader(FakeTree([Control("Kaydet", "button", (100, 200, 180, 240))]))
    asst._approval = lambda: "important"
    ok, msg = await asst.quick("Kaydet butonunu göster")
    assert ok and "Kaydet" in msg
    assert points == [(140, 220)]
    ok, _ = await asst.quick("etiket Dikkat")
    assert ok and labels == ["Dikkat"]


def test_badges_skip_overlapping_controls():
    controls = [
        Control("A", "button", (100, 100, 180, 130)),
        Control("B", "button", (105, 104, 185, 134)),
        Control("C", "button", (200, 100, 280, 130)),
    ]
    picked = spread(controls)
    assert [c.name for c in picked] == ["A", "C"]
    board = BadgeBoard()
    assert board.show(controls, 1) == 2


def test_step_labels_cover_new_actions():
    assert "Çift" in step_label("mouse_double_click", "10, 20")
    assert "Sağ" in step_label("mouse_right_click", "10, 20")
    assert "Üzerine" in step_label("mouse_hover", "10, 20")
    assert "Sürükleniyor" in step_label("mouse_drag", "10, 20 -> 30, 40")
    assert "Yapıştırılıyor" in step_label("paste_text", "x")
    assert "Gösteriliyor" in step_label("ui_point", "Kaydet")
    assert "Etiket" in step_label("screen_label", "Bak")
