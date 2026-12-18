import asyncio

import pytest
from PIL import Image

from kitt.brain.providers import BrainDecision
from kitt.core.badges import BADGE_SECONDS, BadgeBoard
from kitt.core.confirm import INPUT_CONFIRM_SECONDS, ConfirmGate
from kitt.core.esc_watch import LLKHF_INJECTED, WM_KEYDOWN, counts_as_typing, is_confirm_key, is_stop_key
from kitt.core.i18n import language, set_language
from kitt.core.input_guard import InputGuard, KeyCounter
from kitt.core.quick_commands import QuickCommands
from kitt.core.risk import DELETE, PAY, RUN, SAFE, SEND, UNKNOWN, app_key, classify_keys, classify_name, classify_text, judge
from kitt.core.routines import fill_steps, parse_routine, routine_vars, split_run_arg
from kitt.core.screen_control import ScreenControl, ScreenMap, parse_combo
from kitt.core.ui_tree import Control, UiReader, match_control, ranked, target_words
from kitt.core.verify import ClickCheck, changed
from kitt.core.windows import WindowInfo
from kitt.ui.overlay_math import glide, native_to_logical, rect_to_logical
from tests.test_hard_flows import ScriptBrain, _orch
from tests.test_pc_control import FakeInput, FakeWindows, make_assistant


@pytest.fixture(autouse=True)
def _turkish():
    before = language()
    set_language("tr")
    yield
    set_language(before)


class Clock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now


class ScrollInput(FakeInput):
    def scroll(self, direction):
        self.calls.append(("scroll", direction))


class FakeTree:
    def __init__(self, controls, window=7, names=None):
        self.items = list(controls)
        self.win = window
        self.names = names or {}
        self.invoked = []

    def controls(self):
        return list(self.items)

    def invoke(self, control):
        self.invoked.append(control.name)
        return control.invokable

    def name_at(self, x, y):
        return self.names.get((x, y), "")

    def window(self):
        return self.win


class FakeProbe:
    def __init__(self):
        self.held = False
        self.focus = 1
        self.keys = 0

    def buttons_held(self):
        return self.held

    def foreground(self):
        return self.focus

    def typed(self):
        return self.keys


class FrontWindows(FakeWindows):
    def __init__(self, process="chrome.exe"):
        super().__init__()
        self.process = process

    def foreground(self):
        return WindowInfo(9, "front", self.process)


def _screen(fake):
    async def ask():
        return "five"

    async def on_look(path, question):
        return "ok"

    return ScreenControl(ask, on_look, grab_fn=lambda p: ScreenMap(1.0, 0, 0), input_backend=fake)


async def _no_sleep(_):
    await asyncio.sleep(0)


def _controls():
    return [
        Control("Kaydet", "button", (100, 100, 180, 130), invokable=True),
        Control("Şimdi öde", "button", (200, 100, 300, 130), invokable=True),
        Control("Dosyayı sil", "button", (320, 100, 420, 130), invokable=True),
        Control("Ayarlar", "tab", (10, 10, 90, 40), invokable=False),
    ]


def _rig(tmp_path, approval="important", tree=None, probe=None, check=None, windows=None, clock=None):
    fake = ScrollInput()
    asst, saved, _, log = make_assistant(tmp_path, screen=_screen(fake))
    asst._approval = lambda: approval
    asst.ui = UiReader(tree)
    asst.guard = InputGuard(probe, sleep=_no_sleep) if probe is not None else InputGuard()
    asst.badges = BadgeBoard(clock or Clock())
    asst.check = check
    asst._sleep = _no_sleep
    if windows is not None:
        asst.windows._backend = windows
    return asst, fake, log, saved


def test_risk_names_keys_and_levels():
    assert classify_name("Şimdi öde") == PAY
    assert classify_name("Satın al") == PAY
    assert classify_name("Dosyayı sil") == DELETE
    assert classify_name("Kaydetmeden kapat") == DELETE
    assert classify_name("Yanıtla") == SEND
    assert classify_name("Yönetici olarak çalıştır") == RUN
    assert classify_name("Kaydet") == SAFE
    assert classify_name("Siparişlerim") == SAFE
    assert app_key("WindowsTerminal.exe") == "windowsterminal"
    assert classify_keys("enter", "windowsterminal") == RUN
    assert classify_keys("enter", "whatsapp") == SEND
    assert classify_keys("enter", "chrome") == UNKNOWN
    assert classify_keys("ctrl+s", "chrome") == SAFE
    assert classify_keys("delete", "explorer") == DELETE
    assert classify_keys("delete", "code") == SAFE
    assert classify_keys("shift+delete", "chrome") == DELETE
    assert classify_keys("alt+f4", "chrome") == SAFE
    assert classify_text("ls\n", "powershell") == RUN
    assert classify_text("merhaba", "whatsapp") == SAFE
    assert judge(SAFE, "every").ask
    assert not judge(SAFE, "important").ask
    assert judge(UNKNOWN, "important").ask
    assert not judge(UNKNOWN, "important", user_words=True).ask
    assert judge(SEND, "important", user_words=True).ask
    verdict = judge(PAY, "important", user_words=True)
    assert verdict.ask and verdict.strong


def test_quick_commands_cover_turkish_and_english():
    clock = Clock()
    quick = QuickCommands(clock)
    assert quick.match("Aşağı kaydır").steps == [("scroll", "down")]
    quick.done([("scroll", "down")], True)
    clock.now += 5
    assert quick.match("biraz daha").steps == [("scroll", "down")]
    clock.now += 20
    assert quick.match("biraz daha") is None
    assert quick.match("enter'a bas").steps == [("key_combo", "enter")]
    assert quick.match("Kontrol S'ye bas").steps == [("key_combo", "ctrl+s")]
    assert quick.match("press ctrl+shift+t").steps == [("key_combo", "ctrl+shift+t")]
    hit = quick.match("Kaydet butonuna tıkla")
    assert hit.steps[0][0] == "ui_click" and hit.fallback
    assert quick.match("3'e tıkla").steps == [("badge_click", "3")]
    assert quick.match("üçe tıkla").steps == [("badge_click", "3")]
    assert quick.match("numaraları göster").steps == [("badges_show", "")]
    assert quick.match("Şunu yaz Merhaba Dünya.").steps == [("type_text", "Merhaba Dünya")]
    assert quick.match("müziği başlat") is None
    assert quick.match("bunu kaydet") is None


def test_ui_tree_matching_and_ranking():
    controls = _controls()
    assert target_words("Kaydet butonuna") == "kaydet"
    assert match_control(controls, "kaydet butonuna").name == "Kaydet"
    assert match_control(controls, "ayarlar sekmesine").name == "Ayarlar"
    assert match_control(controls, "yazdır") is None
    twins = controls + [Control("Kaydet", "button", (500, 500, 560, 530), invokable=True)]
    assert match_control(twins, "kaydet") is None
    order = [c.name for c in ranked(controls, 10)]
    assert order[0] == "Ayarlar" and order.index("Kaydet") < order.index("Şimdi öde")


def test_badges_expire_and_follow_the_window():
    clock = Clock()
    marks = []
    board = BadgeBoard(clock, on_marks=marks.append)
    assert board.show(_controls(), window=7) == 4
    assert [n for n, _ in marks[-1]] == [1, 2, 3, 4]
    control, reason = board.pick(2, 7)
    assert control is not None and reason == ""
    assert board.pick(9, 7) == (None, "missing")
    assert board.pick(1, 8) == (None, "window")
    assert marks[-1] == []
    board.show(_controls(), window=7)
    clock.now += BADGE_SECONDS + 1
    assert board.pick(1, 7) == (None, "expired")


@pytest.mark.asyncio
async def test_input_guard_stops_on_user_input():
    probe = FakeProbe()
    clock = Clock()

    async def tick(seconds):
        clock.now += seconds

    guard = InputGuard(probe, sleep=tick, clock=clock, hold_limit=5.0)
    guard.settle()
    assert await guard.before("type_text") == ""
    probe.keys = 3
    assert "Klavye" in await guard.before("mouse_click")
    guard.settle()
    probe.focus = 2
    assert "Pencere" in await guard.before("type_text")
    assert await guard.before("mouse_click") == ""
    probe.held = True
    assert "Fare" in await guard.before("mouse_click")
    counter = KeyCounter()
    counter.bump()
    counter.bump()
    assert counter.count == 2


@pytest.mark.asyncio
async def test_click_check_sees_change_or_not():
    blank = Image.new("RGB", (240, 240), (20, 20, 20))
    lit = blank.copy()
    lit.paste((240, 240, 240), (60, 60, 140, 140))
    assert not changed(blank, blank.copy())
    assert changed(blank, lit)
    clock = Clock()

    async def tick(seconds):
        clock.now += seconds

    frames = iter([blank, blank, lit])
    check = ClickCheck(grab=lambda box: next(frames), sleep=tick, clock=clock, settle=1.0)
    before = await check.snap(10, 10)
    assert await check.saw_change(before, 10, 10)
    still = ClickCheck(grab=lambda box: blank, sleep=tick, clock=clock, settle=1.0)
    assert not await still.saw_change(blank, 10, 10)


def test_routine_variables_and_wait_aliases():
    name, steps = parse_routine("ara: open_app chrome; bekle 2; type_text {{konu}}; key_combo enter; kontrol Sonuçlar")
    assert name == "ara"
    assert [a for a, _ in steps] == ["open_app", "wait", "type_text", "key_combo", "expect"]
    assert routine_vars(steps) == ["konu"]
    assert split_run_arg("ara: kedi") == ("ara", "kedi")
    assert split_run_arg("ara: konu=köpek; dil=tr") == ("ara", {"konu": "köpek", "dil": "tr"})
    assert fill_steps(steps, "kedi")[2] == ["type_text", "kedi"]
    with pytest.raises(KeyError):
        fill_steps(steps, {})


@pytest.mark.asyncio
async def test_strong_confirm_refuses_a_spoken_yes():
    clock = Clock()
    gate = ConfirmGate(clock)
    ran = []

    async def run():
        ran.append(1)
        return True, "Ödendi."

    prompt = gate.ask("ödemek", run, strong=True)
    assert "Ctrl+Enter" in prompt and gate.needs_key()
    assert "sesli evet yetmez" in await gate.resolve("evet", spoken=True)
    assert gate.has_pending() and not ran
    assert await gate.resolve("evet") == "Ödendi."
    assert ran == [1]
    gate.ask("ödemek", run, strong=True)
    assert await gate.resolve_key() == "Ödendi."
    gate.ask("tıklamak", run, ttl=INPUT_CONFIRM_SECONDS)
    clock.now += INPUT_CONFIRM_SECONDS + 1
    assert not gate.has_pending()
    assert await gate.resolve_key() is None
    gate.ask("silmek", run, strong=True)
    assert await gate.resolve("hayır", spoken=True) == "Vazgeçildi."


def test_screen_control_keys_and_scroll():
    assert parse_combo("ctrl+plus") == [0x11, 0xBB]
    assert parse_combo("ctrl+minus") == [0x11, 0xBD]
    screen = _screen(ScrollInput())
    assert screen.validate_input("scroll", "down") == ""
    assert screen.validate_input("scroll", "sideways")
    assert screen.run_input("scroll", "up") == (True, "")
    assert screen._input.calls == [("scroll", "up")]


def test_overlay_math_maps_dpi_and_glides():
    screens = [(0, 0, 1280, 720, 1.5), (1920, 0, 1920, 1080, 1.0)]
    assert native_to_logical(300, 150, screens) == (200, 100)
    assert native_to_logical(2000, 50, screens) == (2000, 50)
    assert rect_to_logical((0, 0, 30, 30), screens) == (0, 0, 20, 20)
    assert glide((0, 0), (100, 0), 0) == (0, 0)
    assert glide((0, 0), (100, 0), 1) == (100, 0)
    assert 50 < glide((0, 0), (100, 0), 0.5)[0] < 100


def test_esc_hook_keys():
    assert is_stop_key(WM_KEYDOWN, 0x1B, 0)
    assert not is_stop_key(WM_KEYDOWN, 0x1B, LLKHF_INJECTED)
    assert is_confirm_key(WM_KEYDOWN, 0x0D, 0, ctrl_down=True)
    assert not is_confirm_key(WM_KEYDOWN, 0x0D, 0, ctrl_down=False)
    assert not is_confirm_key(WM_KEYDOWN, 0x0D, LLKHF_INJECTED, ctrl_down=True)
    assert counts_as_typing(WM_KEYDOWN, ord("A"), 0)
    assert not counts_as_typing(WM_KEYDOWN, ord("A"), LLKHF_INJECTED)
    assert not counts_as_typing(WM_KEYDOWN, 0x0D, 0)
    assert not counts_as_typing(WM_KEYDOWN, 0xA2, 0)


@pytest.mark.asyncio
async def test_ui_click_presses_save_without_asking_but_pay_needs_typed_yes(tmp_path):
    tree = FakeTree(_controls())
    asst, fake, _, _ = _rig(tmp_path, tree=tree)
    ok, msg = await asst.run("ui_click", "Kaydet butonuna")
    assert ok and msg == "" and tree.invoked == ["Kaydet"]
    ok, msg = await asst.run("ui_click", "şimdi öde")
    assert ok and "Ctrl+Enter" in msg and tree.invoked == ["Kaydet"]
    assert "sesli evet yetmez" in await asst.confirm.resolve("evet", spoken=True)
    await asst.confirm.resolve("evet")
    assert tree.invoked == ["Kaydet", "Şimdi öde"]
    ok, msg = await asst.run("ui_click", "Ayarlar")
    assert ok and fake.calls == [("click", 50, 25)]


@pytest.mark.asyncio
async def test_every_step_level_asks_even_for_save(tmp_path):
    tree = FakeTree(_controls())
    asst, _, _, _ = _rig(tmp_path, approval="every", tree=tree)
    ok, msg = await asst.run("ui_click", "kaydet")
    assert ok and "Emin misin" in msg and "Ctrl+Enter" not in msg and tree.invoked == []
    assert await asst.confirm.resolve("evet", spoken=True) is not None
    assert tree.invoked == ["Kaydet"]


@pytest.mark.asyncio
async def test_keys_follow_the_front_app(tmp_path):
    asst, fake, _, _ = _rig(tmp_path, windows=FrontWindows("WindowsTerminal.exe"))
    ok, msg = await asst.run("key_combo", "ctrl+s")
    assert ok and msg == "" and fake.calls == [("keys", [0x11, ord("S")])]
    ok, msg = await asst.run("key_combo", "enter")
    assert "Ctrl+Enter" in msg and len(fake.calls) == 1
    asst.confirm.clear()
    ok, msg = await asst.run("type_text", "merhaba")
    assert ok and fake.calls[-1] == ("type", "merhaba")


@pytest.mark.asyncio
async def test_quick_scroll_and_more_run_without_the_brain(tmp_path):
    brain = ScriptBrain()
    asst, fake, log, _ = _rig(tmp_path)
    orch = _orch(tmp_path, brain, on_system_action=asst.runner, on_steps=asst.run_sequence, quick_handler=asst.quick)
    await orch.handle_input("aşağı kaydır", origin="desktop")
    await orch.handle_input("biraz daha", origin="desktop")
    await orch.handle_input("yukarı kaydır", origin="desktop")
    assert fake.calls == [("scroll", "down"), ("scroll", "down"), ("scroll", "up")]
    assert brain.calls == []


@pytest.mark.asyncio
async def test_quick_ui_click_falls_back_to_the_brain_when_missing(tmp_path):
    brain = ScriptBrain({"Yazdır butonuna tıkla": BrainDecision(kind="direct_reply", spoken_reply="Ekrana bakıyorum.")})
    asst, _, _, _ = _rig(tmp_path, tree=FakeTree(_controls()))
    orch = _orch(tmp_path, brain, on_system_action=asst.runner, on_steps=asst.run_sequence, quick_handler=asst.quick)
    resp = await orch.handle_input("Yazdır butonuna tıkla", origin="desktop")
    assert brain.calls == ["Yazdır butonuna tıkla"]
    assert resp.spoken_text == "Ekrana bakıyorum."
    no_tree, _, _, _ = _rig(tmp_path / "b")
    assert await no_tree.quick("Kaydet butonuna tıkla") is None


@pytest.mark.asyncio
async def test_numbered_click_previews_then_runs_on_yes(tmp_path):
    marks = []
    tree = FakeTree(_controls())
    asst, fake, _, _ = _rig(tmp_path, tree=tree)
    asst.badges = BadgeBoard(Clock(), on_marks=marks.append)
    ok, msg = await asst.quick("numaraları göster")
    assert ok and "4 öğe" in msg
    ok, msg = await asst.quick("1'e tıkla")
    assert "Emin misin" in msg and "Ayarlar" in msg
    assert marks[-1] == [(1, (10, 10, 90, 40))]
    assert tree.invoked == []
    await asst.confirm.resolve("evet")
    assert tree.invoked == [] and fake.calls == [("click", 50, 25)]
    assert marks[-1] == []


@pytest.mark.asyncio
async def test_numbered_click_after_window_change_is_refused(tmp_path):
    tree = FakeTree(_controls())
    asst, _, _, _ = _rig(tmp_path, tree=tree)
    await asst.quick("numaraları göster")
    tree.win = 99
    ok, msg = await asst.run("badge_click", "1")
    assert not ok and "Pencere değişti" in msg


@pytest.mark.asyncio
async def test_guard_pauses_the_plan_and_offers_to_resume(tmp_path):
    probe = FakeProbe()
    asst, fake, log, _ = _rig(tmp_path, probe=probe)
    real = asst.runner

    async def runner(action, arg):
        result = await real(action, arg)
        if arg == "ctrl+a":
            probe.keys += 1
        return result

    asst.runner = runner
    ok, msg = await asst.run_sequence(
        [("key_combo", "ctrl+a"), ("key_combo", "ctrl+c"), ("key_combo", "ctrl+v")], user_words=True
    )
    assert ok and "Klavyeyi kullandın" in msg and "kalan 2 adıma" in msg
    assert fake.calls == [("keys", [0x11, ord("A")])]
    await asst.confirm.resolve("evet")
    assert [c[1][1] for c in fake.calls] == [ord("A"), ord("C"), ord("V")]


@pytest.mark.asyncio
async def test_click_without_screen_change_stops_dependent_steps(tmp_path):
    blank = Image.new("RGB", (240, 240))
    clock = Clock()

    async def tick(seconds):
        clock.now += seconds

    check = ClickCheck(grab=lambda box: blank, sleep=tick, clock=clock, settle=0.5)
    asst, fake, log, _ = _rig(tmp_path, approval="every", check=check)
    asst.screen.consent.grant("five")
    await asst.screen.look("")
    ok, msg = await asst.run("mouse_click", "40 40")
    await asst.confirm.resolve("evet")
    assert fake.calls == [("click", 40, 40)]
    asst._approval = lambda: "important"
    asst.ui = UiReader(FakeTree([], names={(40, 40): "Kaydet"}))
    ok, msg = await asst.run_sequence([("mouse_click", "40 40"), ("type_text", "rapor"), ("key_combo", "ctrl+s")])
    assert not ok and "değişiklik görmedim" in msg
    assert fake.calls == [("click", 40, 40), ("click", 40, 40)]


@pytest.mark.asyncio
async def test_routine_with_variables_waits_and_stops_on_missing_element(tmp_path):
    tree = FakeTree([Control("Sonuçlar", "pane", (0, 200, 400, 600))])
    asst, fake, log, saved = _rig(tmp_path, tree=tree)
    ok, msg = await asst.run("routine_save", "ara: type_text {{konu}}; bekle 1; kontrol Sonuçlar; key_combo ctrl+s")
    assert ok and "konu" in msg
    ok, msg = await asst.run("routine_run", "ara")
    assert not ok and "konu" in msg and fake.calls == []
    ok, msg = await asst.run("routine_run", "ara: kedi")
    assert ok and fake.calls == [("type", "kedi"), ("keys", [0x11, ord("S")])]
    tree.items = []
    fake.calls.clear()
    ok, msg = await asst.run("routine_run", "ara: konu=köpek")
    assert not ok and "Sonuçlar" in msg and "kalanlar durduruldu" in msg
    assert fake.calls == [("type", "köpek")]


@pytest.mark.asyncio
async def test_wait_for_gives_up_after_the_limit(tmp_path):
    clock = Clock()

    async def tick(seconds):
        clock.now += seconds

    asst, _, _, _ = _rig(tmp_path, tree=FakeTree([]))
    asst._sleep = tick
    asst._clock = clock
    ok, msg = await asst.run("wait_for", "Tamam")
    assert not ok and "görünmedi" in msg
    asst.ui.tree.items = [Control("Tamam", "button", (0, 0, 40, 20), invokable=True)]
    assert await asst.run("wait_for", "Tamam") == (True, "")


@pytest.mark.asyncio
async def test_escape_during_wait_stops_the_routine(tmp_path):
    asst, fake, _, _ = _rig(tmp_path)

    async def stop(_):
        asst.session.cancel()

    asst._sleep = stop
    asst.routines["r"] = [["wait", "10"], ["key_combo", "ctrl+s"]]
    ok, msg = await asst.run("routine_run", "r")
    assert not ok and "Durduruldu" in msg and fake.calls == []


@pytest.mark.asyncio
async def test_orchestrator_marks_desktop_speech_as_spoken(tmp_path):
    seen = []

    async def confirm(text, spoken=False):
        seen.append(spoken)
        return None

    orch = _orch(tmp_path, ScriptBrain(), confirm_handler=confirm)
    await orch.handle_input("merhaba", origin="desktop")
    await orch.handle_input("merhaba", origin="telegram")
    await orch.handle_input("merhaba", origin="telegram", spoken=True)
    assert seen == [True, False, True]
