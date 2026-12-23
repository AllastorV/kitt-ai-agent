import sys
from types import SimpleNamespace

import pytest

from kitt.core.control_session import ControlSession
from kitt.core.own_input import InputRefused, OwnInput, WindowMap, is_system_arg, key_lparam, pack_point
from kitt.core.screen_control import ScreenControl, ScreenMap, parse_combo
from kitt.core.ui_tree import Control, UiReader, control_at
from kitt.core.windows import WindowInfo
from tests.test_pc_control import FakeInput, make_assistant

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Win32 only")


class FakeOwn(FakeInput):
    def __init__(self, on=True, front=9):
        super().__init__()
        self.on, self.front, self.target = on, front, None

    def enabled(self):
        return self.on

    def leased(self):
        return self.on and self.target is not None

    def pick(self, point=None, handle=0):
        if self.target is None:
            self.target = handle or self.front
        return self.target

    def bind(self, hwnd):
        self.target = hwnd
        return True

    def resume(self, target):
        self.target = target
        return target != "gone"

    def release(self):
        self.target = None

    def window(self):
        return self.target or 0

    def foreground(self):
        return self.front

    def hears(self, x, y):
        return False


class Tree:
    def __init__(self, controls):
        self.items, self.invoked = controls, []

    def controls(self):
        return self.items

    def invoke(self, control):
        self.invoked.append(control.name)
        return True

    def name_at(self, x, y):
        hit = control_at(self.items, x, y)
        return hit.name if hit else ""

    def window(self):
        return 1


def build(tmp_path, own, controls=()):
    shared = FakeInput()

    async def ask():
        return "no"

    async def look(path, question):
        return ""

    screen = ScreenControl(ask, look, grab_fn=lambda p: ScreenMap(1.0, 0, 0), input_backend=shared, own=own)
    screen._map = ScreenMap(1.0, 0, 0)
    asst, *_ = make_assistant(tmp_path, screen=screen)
    asst.own = own
    asst.ui = UiReader(Tree(list(controls)))
    asst.session.subscribe(lambda active, persona: active or own.release())
    asst._approval = lambda: "important"
    return asst, shared


def test_message_packing():
    assert pack_point(-5, 7) == 0x0007FFFB
    assert key_lparam(0x25, 0x4B, False, False) == 0x014B0001
    assert key_lparam(0x41, 0x1E, True, True) & 0xFFFFFFFF == 0xE01E0001
    assert is_system_arg("alt+tab") and is_system_arg("win+d")
    assert not is_system_arg("ctrl+s") and not is_system_arg("???")


def test_window_map_follows_a_moved_window_and_refuses_a_resized_one():
    rect = [100, 100, 500, 400]
    seen = WindowMap(2.0, 100, 100, 7, (400, 300), lambda hwnd: tuple(rect))
    assert seen.to_screen(10, 20) == (120, 140)
    rect[:] = [300, 50, 700, 350]
    assert seen.to_screen(10, 20) == (320, 90)
    rect[:] = [300, 50, 900, 350]
    with pytest.raises(InputRefused):
        seen.to_screen(10, 20)


def test_control_at_picks_the_smallest_match():
    outer, inner = Control("Liste", "listitem", (0, 0, 200, 200)), Control("Sil", "button", (10, 10, 40, 40))
    assert control_at([outer, inner], 20, 20) is inner
    assert control_at([outer, inner], 500, 20) is None


def test_system_shortcuts_go_to_the_shared_keyboard():
    shared = FakeInput()
    own = OwnInput(shared=shared)
    own.keys(parse_combo("alt+tab"))
    assert shared.calls == [("keys", parse_combo("alt+tab"))]
    with pytest.raises(InputRefused):
        own.keys(parse_combo("ctrl+s"))


@pytest.mark.asyncio
async def test_own_pointer_types_while_the_user_types_elsewhere(tmp_path):
    own = FakeOwn(front=9)
    asst, shared = build(tmp_path, own)
    asst.windows._backend.items = [WindowInfo(5, "Taslak - Word", "WINWORD.EXE")]
    asst.guard.probe = SimpleNamespace(buttons_held=lambda: True, typed=lambda: 99, foreground=lambda: 9)
    ok, detail = await asst.run_sequence([("own_window", "word"), ("type_text", "merhaba")])
    assert ok, detail
    assert own.calls == [("type", "merhaba")] and shared.calls == []
    assert own.target is None


@pytest.mark.asyncio
async def test_turning_it_off_uses_the_shared_input(tmp_path):
    own = FakeOwn(on=False)
    asst, shared = build(tmp_path, own)
    assert (await asst.run("type_text", "merhaba"))[0]
    assert shared.calls == [("type", "merhaba")] and own.calls == []


@pytest.mark.asyncio
async def test_coordinate_click_still_asks_for_a_dangerous_button(tmp_path):
    own = FakeOwn(front=9)
    asst, _ = build(tmp_path, own, [Control("Sil", "button", (0, 0, 100, 100), True)])
    ok, question = await asst.run("mouse_click", "20 20")
    assert ok and "20 20" in question
    assert asst.ui.tree.invoked == [] and own.calls == []


@pytest.mark.asyncio
async def test_confirmation_returns_to_the_same_window(tmp_path):
    own = FakeOwn(front=5)
    asst, _ = build(tmp_path, own, [Control("Sil", "button", (0, 0, 100, 100), True)])
    await asst.run("ui_click", "Sil")
    own.release()
    own.front = 77
    seen = []
    asst.ui.tree.invoke = lambda control: seen.append(own.target) or True
    run = asst.confirm._pending.run if hasattr(asst.confirm, "_pending") else None
    assert run is not None
    assert (await run())[0]
    assert seen == [5] and own.target is None


def test_session_stays_busy_while_held():
    session = ControlSession()
    assert not session.busy
    with session.holding():
        assert session.busy and not session.active
    assert not session.busy


def test_cursor_tag_stays_on_the_screen():
    from PyQt6.QtCore import QPointF, QRectF

    from kitt.ui.control_overlay import tag_box

    screen = QRectF(0, 0, 1920, 1080)
    for x in (0, 960, 1850, 1919):
        for y in (0, 540, 1040, 1079):
            assert screen.contains(tag_box(QPointF(x, y), 60, screen)), (x, y)


def test_cursor_tag_shows_only_on_the_screen_holding_the_tip(monkeypatch):
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QColor, QImage, QPainter
    from PyQt6.QtWidgets import QApplication

    from kitt.ui import control_overlay

    app = QApplication.instance() or QApplication([])
    overlay = control_overlay.ControlOverlay()
    drawn = []
    real = control_overlay.tag_box
    monkeypatch.setattr(control_overlay, "tag_box", lambda *a, **k: drawn.append(1) or real(*a, **k))
    image = QImage(200, 100, QImage.Format.Format_ARGB32)
    for x, count in ((199, 1), (200, 1), (0, 2), (-1, 2)):
        painter = QPainter(image)
        overlay._paint_arrow(painter, QPointF(x, 50), QColor("red"))
        painter.end()
        assert len(drawn) == count, x
    overlay.close()
    assert app is not None
