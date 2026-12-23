import ctypes
import time

import pytest

from kitt.core.own_input import InputRefused, OwnInput
from kitt.core.screen_control import parse_combo
from tests.live.live_kit import only_live, wait_until

pytestmark = only_live()

TEXT = "Merhaba çğıöşü İĞŞÇÖÜ KITT"


def _no_shared_input(monkeypatch) -> list[str]:
    used = []
    for name in ("SetCursorPos", "mouse_event", "keybd_event", "SendInput", "ClipCursor", "SetForegroundWindow"):
        monkeypatch.setattr(ctypes.windll.user32, name, lambda *a, name=name: used.append(name))
    return used


@pytest.fixture
def covered(launch, monkeypatch):
    target = launch("KITT Arka", 160, 160)
    cover = launch("KITT Ön", 160, 160)
    cover.front()
    own = OwnInput()
    assert own.bind(target.hwnd)
    used = _no_shared_input(monkeypatch)
    yield own, target, cover
    assert not used, "ortak fare ya da klavye kullanıldı"
    assert own.foreground() != target.hwnd, "odak çalındı"
    assert not [x for x in cover.lines() if x.startswith(("click", "text", "key", "scroll"))], "girdi öndeki pencereye gitti"


def test_click_reaches_the_covered_window(covered):
    own, target, _ = covered
    own.click(*target.center("Ayarlar"))
    assert target.saw("click Ayarlar"), target.lines()[-3:]


def test_typing_reaches_the_covered_field(covered):
    own, target, _ = covered
    own.click(*target.center("Not"))
    own.type_text(TEXT)
    assert target.saw(f"text {TEXT}"), target.last("text ")


def test_shortcut_reaches_the_covered_window(covered):
    own, target, _ = covered
    own.keys(parse_combo("ctrl+s"))
    assert target.saw("key ctrl+s"), target.lines()[-3:]


def test_select_all_replaces_the_text(covered):
    own, target, _ = covered
    own.click(*target.center("Not"))
    own.type_text("eski")
    own.keys(parse_combo("ctrl+a"))
    own.type_text("yeni")
    assert target.saw("text yeni"), target.last("text ")


def test_scroll_reaches_the_covered_list(covered):
    own, target, _ = covered
    own.hover(*target.center("Liste"))
    own.scroll("down")
    assert wait_until(lambda: target.last("scroll ") not in ("", "scroll 0"), 3.0)


def test_capture_shows_the_covered_window(covered):
    own, target, _ = covered
    box = target.geom("Kaydet")
    pixel = (box[0] + 6, (box[1] + box[3]) // 2)
    red = own.region((*pixel, pixel[0] + 1, pixel[1] + 1)).getpixel((0, 0))
    own.click(*target.center("Kaydet"))
    assert target.saw("click Kaydet")
    time.sleep(0.2)
    green = own.region((*pixel, pixel[0] + 1, pixel[1] + 1)).getpixel((0, 0))
    assert red[0] > red[1] and green[1] > green[0], (red, green)


def test_points_outside_and_closed_windows_are_refused(covered):
    own, target, _ = covered
    with pytest.raises(InputRefused):
        own.click(-30000, -30000)
    target.close()
    assert wait_until(lambda: not ctypes.windll.user32.IsWindow(target.hwnd), 5.0)
    with pytest.raises(InputRefused):
        own.type_text("x")


def test_a_newly_opened_window_becomes_the_target(launch):
    front = launch("KITT Eski", 160, 160)
    front.front()
    own = OwnInput()
    own.expect_window(lambda hwnd: False)
    fresh = launch("KITT Yeni", 220, 220)
    front.front()
    assert own.pick() == fresh.hwnd
    own.release()
    assert own.pick() == front.hwnd


@pytest.mark.asyncio
async def test_assistant_works_behind_the_user_window(covered, tmp_path):
    from kitt.core.screen_control import ScreenControl, ScreenMap
    from kitt.core.ui_tree import UiaTree, UiReader
    from kitt.core.windows import WindowControl
    from tests.test_pc_control import make_assistant

    own, target, _ = covered
    own.release()

    async def allow() -> str:
        return "five"

    async def look(path, question) -> str:
        return ""

    screen = ScreenControl(allow, look, own=own)
    screen._map = ScreenMap(1.0, 0, 0)
    assistant, *_ = make_assistant(tmp_path, screen=screen)
    assistant.own, assistant.windows, assistant.ui = own, WindowControl(), UiReader(UiaTree(own))
    assistant._approval = lambda: "important"
    ok, detail = await assistant.run_sequence([
        ("own_window", "KITT Arka"), ("ui_click", "Ayarlar"), ("mouse_click", "{} {}".format(*target.center("Not"))),
        ("type_text", "arkadan yazdım"),
        ("ui_click", "Sil"),
    ])
    assert ok and "Sil" in detail, detail
    assert target.saw("click Ayarlar") and target.saw("text arkadan yazdım"), target.lines()[-4:]
    assert not target.saw("click Sil", 0.5)
