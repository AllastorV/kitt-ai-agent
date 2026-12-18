import asyncio
import ctypes
import time

import pytest

from kitt.core.esc_watch import EscWatcher
from kitt.core.input_guard import InputGuard, KeyCounter, Win32Probe
from kitt.core.screen_control import Win32Input, parse_combo
from tests.live.live_kit import interactive, only_live, wait_until

pytestmark = only_live()


TURKISH = "Merhaba çğıöşü İĞŞÇÖÜ 🚗 KITT"


def _focus_note(target):
    target.front()
    Win32Input().click(*target.center("Not"))
    time.sleep(0.2)


def test_typing_unicode_reaches_the_field(target):
    _focus_note(target)
    Win32Input().type_text(TURKISH)
    assert target.saw(f"text {TURKISH}"), target.last("text ")


def test_typing_stops_when_cancelled(target):
    _focus_note(target)
    calls = []

    def stop() -> bool:
        calls.append(1)
        return len(calls) > 40

    Win32Input(stop).type_text("x" * 500)
    assert wait_until(lambda: target.last("text ") == "text " + "x" * 40, 3.0), target.last("text ")[:60]


def test_key_combo_reaches_the_window(target):
    target.front()
    Win32Input().keys(parse_combo("ctrl+s"))
    assert target.saw("key ctrl+s")


def test_scroll_moves_the_list_both_ways(target):
    target.front()
    Win32Input().click(*target.center("Liste"))
    Win32Input().scroll("down")
    assert wait_until(lambda: target.last("scroll ") not in ("", "scroll 0"), 3.0), "aşağı kaydırma işlemedi"
    for _ in range(6):
        Win32Input().scroll("up")
    assert target.saw("scroll 0")


def test_probe_sees_the_foreground_and_held_buttons(target):
    probe = Win32Probe(KeyCounter())
    target.front()
    assert probe.foreground() == target.hwnd
    assert not probe.buttons_held()
    user32 = ctypes.windll.user32
    user32.SetCursorPos(*target.center("Sabit"))
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    try:
        assert wait_until(probe.buttons_held, 1.0)
    finally:
        user32.mouse_event(0x0004, 0, 0, 0, 0)
    assert wait_until(lambda: not probe.buttons_held(), 1.0)


@pytest.mark.asyncio
async def test_guard_stops_typing_after_a_focus_change(target, launch):
    guard = InputGuard(Win32Probe(KeyCounter()))
    target.front()
    guard.settle()
    assert await guard.before("type_text") == ""
    launch("KITT Test Odak", 720, 140)
    assert "Pencere değişti" in await guard.before("type_text")
    assert await guard.before("scroll") == ""


def test_escape_hook_arms_and_ignores_injected_keys(target):
    hits, confirms, counter = [], [], KeyCounter()
    watcher = EscWatcher(lambda: hits.append(1), on_confirm=lambda: confirms.append(1) or True, counter=counter)
    watcher.arm()
    try:
        assert wait_until(lambda: watcher.armed, 3.0), "klavye kancası kurulamadı"
        target.front()
        Win32Input().keys(parse_combo("esc"))
        Win32Input().keys(parse_combo("a"))
        Win32Input().keys(parse_combo("ctrl+enter"))
        time.sleep(0.5)
        assert hits == [] and confirms == [] and counter.count == 0
        watcher.disarm()
        assert wait_until(lambda: not watcher.armed, 3.0)
    finally:
        watcher.close()


@pytest.fixture
def ask(capsys):
    def prompt(text: str, check, timeout: float = 20.0) -> bool:
        with capsys.disabled():
            print(f"\n>>> {text} ({int(timeout)} sn)", flush=True)
        return bool(wait_until(check, timeout, 0.05))

    return prompt


@pytest.mark.skipif(not interactive(), reason="etkileşimli mod kapalı")
def test_real_escape_ctrl_enter_and_typing(ask):
    hits, confirms, counter = [], [], KeyCounter()
    watcher = EscWatcher(lambda: hits.append(1), on_confirm=lambda: confirms.append(1) or True, counter=counter)
    watcher.arm()
    try:
        assert wait_until(lambda: watcher.armed, 3.0)
        assert ask("Esc tuşuna bas", lambda: hits), "Esc yakalanmadı"
        assert ask("Ctrl+Enter'a bas", lambda: confirms), "Ctrl+Enter yakalanmadı"
        assert ask("Herhangi bir harfe bas", lambda: counter.count > 0), "tuş sayılmadı"
    finally:
        watcher.close()


@pytest.mark.skipif(not interactive(), reason="etkileşimli mod kapalı")
@pytest.mark.asyncio
async def test_real_mouse_hold_pauses_the_guard(ask):
    probe = Win32Probe(KeyCounter())
    assert await asyncio.to_thread(ask, "Fare sol tuşunu boş bir yerde 1 saniye basılı tut", probe.buttons_held)
    guard = InputGuard(probe, hold_limit=0.5)
    guard.settle()
    held = await asyncio.to_thread(ask, "Şimdi 2 saniye basılı tut", probe.buttons_held)
    assert held and "basılı" in await guard.before("mouse_click")
