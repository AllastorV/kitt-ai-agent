import asyncio

import pytest

from kitt.core.badges import BadgeBoard
from kitt.core.screen_control import ScreenControl, Win32Input
from kitt.core.ui_tree import UiaTree, UiReader
from kitt.core.windows import Win32Windows, WindowControl
from tests.live.live_kit import only_live, window_dpi, window_rect
from tests.test_pc_control import make_assistant

pytestmark = only_live()


TOLERANCE = 3


def _near(a, b, tol=TOLERANCE):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _reader():
    return UiReader(UiaTree())


async def _controls(target):
    target.front()
    reader = _reader()
    for _ in range(20):
        found = await reader.controls()
        if found:
            return reader, found
        await asyncio.sleep(0.1)
    return reader, []


def _assistant(tmp_path, reader, approval="important"):
    screen = ScreenControl(lambda: asyncio.sleep(0, "no"), lambda p, q: asyncio.sleep(0, ""), input_backend=Win32Input())
    asst, _, _, _ = make_assistant(tmp_path, screen=screen)
    asst.windows = WindowControl(Win32Windows())
    asst.ui = reader
    asst.badges = BadgeBoard()
    asst._approval = lambda: approval
    return asst


@pytest.mark.asyncio
async def test_uia_reads_the_foreground_window(target):
    reader, found = await _controls(target)
    names = {c.name for c in found}
    assert {"Kaydet", "Ayarlar", "Sil"} <= names, names
    assert await reader.window() == target.hwnd
    roles = {c.name: c.role for c in found}
    assert roles["Kaydet"] == "button" and roles.get("Not kutusu") == "edit"


@pytest.mark.asyncio
async def test_uia_coordinates_match_physical_pixels_at_current_dpi(target):
    _, found = await _controls(target)
    by_name = {c.name: c for c in found}
    for name in ("Kaydet", "Ayarlar", "Sil"):
        assert _near(by_name[name].rect, target.geom(name)), (name, by_name[name].rect, target.geom(name), window_dpi(target.hwnd))
    left, top, right, bottom = window_rect(target.hwnd)
    for name in ("Kaydet", "Sil"):
        x, y = by_name[name].center
        assert left <= x <= right and top <= y <= bottom


@pytest.mark.asyncio
async def test_match_finds_turkish_phrases(target):
    reader, _ = await _controls(target)
    assert (await reader.find("kaydet butonuna")).name == "Kaydet"
    assert (await reader.find("Ayarlar'a")).name == "Ayarlar"
    assert (await reader.find("sil düğmesi")).name == "Sil"
    assert await reader.find("yayınla") is None


@pytest.mark.asyncio
async def test_invoke_presses_a_button_without_the_mouse(target):
    reader, _ = await _controls(target)
    control = await reader.find("Kaydet")
    assert control.invokable
    assert await reader.invoke(control)
    assert target.saw("click Kaydet")


@pytest.mark.asyncio
async def test_pointer_click_lands_on_the_uia_center(target):
    reader, _ = await _controls(target)
    control = await reader.find("Ayarlar")
    await asyncio.to_thread(Win32Input().click, *control.center)
    assert target.saw("click Ayarlar"), f"dpi {window_dpi(target.hwnd)}"


@pytest.mark.asyncio
async def test_name_at_reads_the_control_under_a_point(target):
    reader, _ = await _controls(target)
    x, y = target.center("Sil")
    assert await reader.name_at(x, y) == "Sil"


@pytest.mark.asyncio
async def test_badges_number_real_controls_and_follow_the_window(target, launch):
    reader, found = await _controls(target)
    board = BadgeBoard()
    count = board.show(found, target.hwnd)
    assert count >= 4
    numbers = {c.name: i + 1 for i, c in enumerate(board._board.controls)}
    control, reason = board.peek(numbers["Sil"], target.hwnd)
    assert control.name == "Sil" and reason == ""
    other = launch("KITT Test Diger", 700, 160)
    assert (await reader.window()) == other.hwnd
    assert board.peek(numbers["Sil"], other.hwnd)[1] == "window"


@pytest.mark.asyncio
async def test_assistant_clicks_safe_buttons_and_asks_before_delete(target, tmp_path):
    reader, _ = await _controls(target)
    asst = _assistant(tmp_path, reader)
    ok, msg = await asst.run_sequence([("ui_click", "Kaydet")], user_words=True)
    assert ok, msg
    assert target.saw("click Kaydet")
    target.front()
    ok, msg = await asst.run("ui_click", "Sil")
    assert "Emin misin" in msg
    await asyncio.sleep(0.5)
    assert "click Sil" not in target.lines()
    target.front()
    await asst.confirm.resolve("evet")
    assert target.saw("click Sil")


@pytest.mark.asyncio
async def test_assistant_badge_flow_clicks_the_numbered_item(target, tmp_path):
    reader, _ = await _controls(target)
    asst = _assistant(tmp_path, reader)
    ok, msg = await asst.run("badges_show", "")
    assert ok, msg
    number = 1 + [c.name for c in asst.badges._board.controls].index("Ayarlar")
    target.front()
    ok, msg = await asst.run_sequence([("badge_click", str(number))], user_words=True)
    assert ok and "Emin misin" in msg, msg
    target.front()
    await asst.confirm.resolve("evet")
    assert target.saw("click Ayarlar")
    assert not asst.badges.showing
