import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from kitt.agents.manager import AgentManager
from kitt.brain.obsidian import ObsidianContextReader
from kitt.brain.providers import AnthropicBrain, BrainDecision, BrainProvider, parse_brain_decision
from kitt.brain.vault_search import VaultSearch
from kitt.config import KittConfig, redact_config
from kitt.core.apps import AppIndex
from kitt.core.assistant import AssistantActions
from kitt.core.confirm import ConfirmGate
from kitt.core.events import EventBus
from kitt.core.gcal import CalEvent
from kitt.core.home_assistant import HomeAssistant
from kitt.core.i18n import language, set_language
from kitt.core.orchestrator import KittOrchestrator
from kitt.core.pc_settings import PcSettings, parse_percent
from kitt.core.proactive import BriefClock, MeetingWatch, parse_hhmm
from kitt.core.reminders import ReminderStore, parse_reminder
from kitt.core.routines import parse_routine
from kitt.core.safety import ApprovalGate
from kitt.core.screen_control import ScreenControl, ScreenMap, parse_combo
from kitt.core.windows import WindowControl, WindowInfo, find_window, snap_rect
from kitt.voice.wake_word import PhraseSegmenter, contains_wake_word


@pytest.fixture(autouse=True)
def _turkish():
    before = language()
    set_language("tr")
    yield
    set_language(before)


class FakeWindows:
    def __init__(self):
        self.calls = []
        self.items = [
            WindowInfo(1, "Inbox - Google Chrome", "chrome.exe"),
            WindowInfo(2, "Spotify Premium", "Spotify.exe"),
            WindowInfo(3, "proje.py - Visual Studio Code", "Code.exe"),
        ]

    def list_windows(self):
        return self.items

    def focus(self, h):
        self.calls.append(("focus", h))

    def minimize(self, h):
        self.calls.append(("min", h))

    def maximize(self, h):
        self.calls.append(("max", h))

    def close(self, h):
        self.calls.append(("close", h))

    def move(self, h, x, y, w, hh):
        self.calls.append(("move", h, x, y, w, hh))

    def work_area(self, h):
        return (0, 0, 1920, 1040)


class FakeInput:
    def __init__(self):
        self.calls = []

    def click(self, x, y):
        self.calls.append(("click", x, y))

    def keys(self, codes):
        self.calls.append(("keys", codes))

    def type_text(self, text):
        self.calls.append(("type", text))


def make_assistant(tmp_path, home=None, screen=None, runner_log=None):
    saved = {}
    opened = []
    asst = AssistantActions(
        windows=WindowControl(FakeWindows()),
        settings=PcSettings(run_ps=lambda s: 0, run_cmd=lambda c: (0, ""), suspend=lambda: None),
        apps=AppIndex([tmp_path / "start"]),
        reminders=ReminderStore(tmp_path / "rem.json"),
        home=home or HomeAssistant("", ""),
        screen=screen,
        routines={},
        save_routines=lambda r: saved.update(r),
        open_target=opened.append,
        now=lambda: datetime(2026, 12, 18, 10, 0),
    )
    log = runner_log if runner_log is not None else []

    async def runner(action, arg):
        log.append((action, arg))
        if asst.handles(action):
            return await asst.run(action, arg)
        return (action != "fail"), ""

    asst.runner = runner
    return asst, saved, opened, log


def test_find_window_by_process_and_title():
    wins = FakeWindows().items
    assert find_window(wins, "spotify").handle == 2
    assert find_window(wins, "chrome").handle == 1
    assert find_window(wins, "visual studio").handle == 3
    assert find_window(wins, "word") is None


def test_snap_rect_halves():
    assert snap_rect((0, 0, 1920, 1040), "right") == (960, 0, 960, 1040)
    assert snap_rect((0, 0, 1920, 1040), "bottom_left") == (0, 520, 960, 520)


def test_window_snap_moves_matching_window():
    backend = FakeWindows()
    ok, _ = WindowControl(backend).run("window_snap", "chrome sag")
    assert ok
    assert ("move", 1, 960, 0, 960, 1040) in backend.calls
    ok, msg = WindowControl(backend).run("window_snap", "chrome yana")
    assert not ok and "yaslayacağımı" in msg


def test_pc_settings_volume_and_power():
    scripts, cmds = [], []
    pc = PcSettings(run_ps=lambda s: scripts.append(s) or 0, run_cmd=lambda c: cmds.append(c) or (0, ""), suspend=lambda: None)
    ok, msg = pc.run("volume_set", "yüzde 30")
    assert ok and "30" in msg and "0.30" in scripts[0]
    assert pc.run("volume_set", "") [0] is False
    assert pc.run("shutdown", "")[0]
    assert cmds[-1] == ["shutdown", "/s", "/t", "60"]
    assert parse_percent("150") == 100


def test_wifi_status_reads_ssid():
    out = "    Name : Wi-Fi\n    SSID                   : EvAgi\n    BSSID : aa\n"
    pc = PcSettings(run_ps=lambda s: 0, run_cmd=lambda c: (0, out), suspend=lambda: None)
    assert "EvAgi" in pc.run("wifi_status", "")[1]


def test_app_index_fuzzy(tmp_path):
    root = tmp_path / "start" / "Programs"
    root.mkdir(parents=True)
    for name in ("Spotify.lnk", "Visual Studio Code.lnk", "Uninstall Spotify.lnk", "DaVinci Resolve.lnk"):
        (root / name).write_text("x")
    idx = AppIndex([tmp_path / "start"])
    assert idx.find("spotify").name == "Spotify.lnk"
    assert idx.find("davinci").name == "DaVinci Resolve.lnk"
    assert idx.find("visual studo code").name == "Visual Studio Code.lnk"
    assert idx.find("photoshop") is None


def test_parse_routine():
    name, steps = parse_routine("Çalışma Modu: app_find spotify ; window_snap chrome sag; volume_set 30")
    assert name == "calisma modu"
    assert steps == [["app_find", "spotify"], ["window_snap", "chrome sag"], ["volume_set", "30"]]
    with pytest.raises(ValueError):
        parse_routine("adsiz")


@pytest.mark.asyncio
async def test_routine_save_and_run(tmp_path):
    asst, saved, _, log = make_assistant(tmp_path)
    ok, _ = await asst.run("routine_save", "sabah: open_app spotify ; volume_set 30")
    assert ok and "sabah" in saved
    log.clear()
    ok, _ = await asst.run("routine_run", "Sabah")
    assert ok
    assert log == [("open_app", "spotify"), ("volume_set", "30")]
    ok, _ = await asst.run("routine_save", "x: routine_run sabah")
    assert not ok


@pytest.mark.asyncio
async def test_sequence_stops_on_failure(tmp_path):
    asst, _, _, log = make_assistant(tmp_path)
    ok, msg = await asst.run_sequence([("open_app", "a"), ("fail", ""), ("open_app", "b")])
    assert not ok
    assert ("open_app", "b") not in log
    assert "1 adım" in msg


@pytest.mark.asyncio
async def test_power_action_waits_for_yes(tmp_path):
    asst, _, _, log = make_assistant(tmp_path)
    ok, msg = await asst.run_sequence([("volume_set", "20"), ("shutdown", ""), ("mute", "")])
    assert ok and "Emin misin" in msg
    assert ("shutdown", "") not in log and ("mute", "") not in log
    assert await asst.confirm.resolve("bugün hava güzel") is None
    reply = await asst.confirm.resolve("evet")
    assert reply
    assert ("mute", "") in log


@pytest.mark.asyncio
async def test_confirm_gate_no_and_expiry():
    clock = [0.0]
    gate = ConfirmGate(clock=lambda: clock[0])
    ran = []

    async def run():
        ran.append(1)
        return True, ""

    gate.ask("x", run)
    assert await gate.resolve("hayır") == "Vazgeçildi."
    gate.ask("x", run)
    clock[0] = 999.0
    assert await gate.resolve("evet") is None
    assert ran == []


def test_reminder_parse_and_due(tmp_path):
    now = datetime(2026, 12, 18, 10, 0)
    when, text = parse_reminder("30 dk | çayı kapat", now)
    assert when == now + timedelta(minutes=30) and text == "çayı kapat"
    when, _ = parse_reminder("09:00 | toplantı", now)
    assert when.day == 19
    store = ReminderStore(tmp_path / "r.json")
    store.add(now + timedelta(minutes=5), "a")
    store.add(now + timedelta(hours=2), "b")
    assert [r.text for r in store.pop_due(now + timedelta(minutes=6))] == ["a"]
    assert [r.text for r in ReminderStore(tmp_path / "r.json").list()] == ["b"]
    assert store.delete("b") and not store.list()


@pytest.mark.asyncio
async def test_reminder_actions(tmp_path):
    asst, *_ = make_assistant(tmp_path)
    ok, msg = await asst.run("reminder_add", "2026-12-18 15:00 | ilaç")
    assert ok and "15:00" in msg
    assert not (await asst.run("reminder_add", "2026-12-17 15:00 | eski"))[0]
    assert "ilaç" in (await asst.run("reminder_list", ""))[1]


def test_parse_brain_decision_steps():
    raw = json.dumps({
        "kind": "system", "spoken_reply": "Hazırlıyorum.",
        "steps": [{"action": "open_app", "arg": "spotify"}, {"action": "window_snap", "arg": "chrome sag"}],
    })
    d = parse_brain_decision(raw)
    assert d.system_action == "open_app"
    assert d.steps == [("open_app", "spotify"), ("window_snap", "chrome sag")]
    single = parse_brain_decision(json.dumps({"kind": "system", "spoken_reply": "x", "system": {"action": "mute"}}))
    assert single.steps == [] and single.system_action == "mute"


class FixedBrain(BrainProvider):
    def __init__(self, decision):
        super().__init__(KittConfig())
        self.decision = decision

    async def decide(self, *a, **k):
        return self.decision


@pytest.mark.asyncio
async def test_orchestrator_runs_steps_and_vault_search(tmp_path):
    cfg = KittConfig(obsidian_vault_path=str(tmp_path))
    bus = EventBus()
    mgr = AgentManager(cfg, bus, on_notify=lambda m, o: None, sessions_path=tmp_path / "s.json", shim_dir=tmp_path / "sh")
    ran = []

    async def on_steps(steps):
        ran.append(steps)
        return True, "bitti"

    async def on_action(a, b):
        return True, ""

    brain = FixedBrain(BrainDecision(kind="system", spoken_reply="ok", system_action="a", steps=[("a", "1"), ("b", "2")]))
    orch = KittOrchestrator(
        cfg=cfg, bus=bus, brain=brain, obsidian=ObsidianContextReader(tmp_path), agents=mgr,
        approval_gate=ApprovalGate(), on_system_action=on_action, on_steps=on_steps,
        search_provider=lambda text: "",
    )
    resp = await orch.handle_input("iki iş yap")
    assert ran == [[("a", "1"), ("b", "2")]]
    assert resp.spoken_text == "bitti"


def test_vault_search_finds_heading_chunk(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "KITT.md").write_text("# Plan\nWake word yerel çalışacak.\n## Ev\nHome Assistant garaj kapısı.\n", encoding="utf-8")
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / ".obsidian" / "x.md").write_text("garaj kapısı garaj", encoding="utf-8")
    vs = VaultSearch(tmp_path)
    hits = vs.search("garaj kapısı ne durumda")
    assert hits and hits[0].heading == "Ev"
    assert all(h.note != "x" for h in hits)
    assert "KITT > Ev" in vs.context_block("garaj kapısı")
    assert vs.search("tamamen alakasız kelimeler") == []


def _ha_fetch(log):
    states = [
        {"entity_id": "light.salon", "state": "off", "attributes": {"friendly_name": "Salon Lambası"}},
        {"entity_id": "cover.garaj", "state": "closed", "attributes": {"friendly_name": "Garaj Kapısı"}},
        {"entity_id": "sensor.sicaklik", "state": "21.5", "attributes": {"friendly_name": "Sıcaklık", "unit_of_measurement": "°C"}},
    ]

    def fetch(method, url, headers, body):
        log.append((method, url, headers.get("Authorization"), body))
        if url.endswith("/api/states"):
            return 200, json.dumps(states).encode()
        return 200, b"[]"

    return fetch


@pytest.mark.asyncio
async def test_home_assistant_flow(tmp_path):
    log = []
    home = HomeAssistant("http://ha.local:8123/", "tok", fetch=_ha_fetch(log))
    asst, *_ = make_assistant(tmp_path, home=home)
    ok, _ = await asst.run("ha_on", "salon lambası")
    assert ok
    assert log[-1][1] == "http://ha.local:8123/api/services/homeassistant/turn_on"
    assert log[-1][2] == "Bearer tok"
    ok, msg = await asst.run("ha_on", "garaj")
    assert "Emin misin" in msg
    assert not any("cover/open_cover" in entry[1] for entry in log)
    await asst.confirm.resolve("evet")
    assert any("cover/open_cover" in entry[1] for entry in log)
    assert "21.5 °C" in (await asst.run("ha_state", "sıcaklık"))[1]


@pytest.mark.asyncio
async def test_home_assistant_not_configured(tmp_path):
    asst, *_ = make_assistant(tmp_path)
    ok, msg = await asst.run("ha_on", "salon")
    assert not ok and "bağlı değil" in msg


@pytest.mark.asyncio
async def test_screen_look_needs_consent_and_deletes(tmp_path):
    seen = []
    answers = ["no", "five"]

    async def ask():
        return answers.pop(0)

    async def on_look(path, question):
        seen.append(path)
        assert path.exists()
        return "Ekranda kod var."

    def fake_grab(path):
        Path(path).write_bytes(b"png")
        return ScreenMap(2.0, -1920, 0)

    sc = ScreenControl(ask, on_look, grab_fn=fake_grab, input_backend=FakeInput())
    ok, msg = await sc.look("")
    assert not ok and not seen
    ok, msg = await sc.look("ne var")
    assert ok and msg == "Ekranda kod var."
    assert not seen[0].exists()
    assert sc.consent.allowed()


@pytest.mark.asyncio
async def test_click_needs_look_and_yes(tmp_path):
    fake = FakeInput()

    async def ask():
        return "once"

    async def on_look(path, q):
        return ""

    def fake_grab(path):
        Path(path).write_bytes(b"png")
        return ScreenMap(2.0, -1920, 0)

    sc = ScreenControl(ask, on_look, grab_fn=fake_grab, input_backend=fake)
    asst, *_ = make_assistant(tmp_path, screen=sc)
    ok, msg = await asst.run("mouse_click", "100 50")
    assert not ok and "bakmam" in msg
    await asst.run("screen_look", "")
    ok, msg = await asst.run("mouse_click", "100 50")
    assert "Emin misin" in msg and fake.calls == []
    await asst.confirm.resolve("evet")
    assert fake.calls == [("click", -1720, 100)]


def test_parse_combo():
    assert parse_combo("ctrl+s") == [0x11, ord("S")]
    with pytest.raises(ValueError):
        parse_combo("ctrl+bilinmeyen")


def test_wake_word_detection():
    assert contains_wake_word("Hey KITT, sesi aç") == "kitt"
    assert contains_wake_word("karr buraya bak") == "karr"
    assert contains_wake_word("kar yağıyor") == ""
    assert contains_wake_word("kitap okuyorum") == ""


def test_phrase_segmenter():
    import array

    loud = array.array("h", [12000, -12000] * 512).tobytes()
    quiet = bytes(2048)
    seg = PhraseSegmenter()
    assert seg.feed(quiet) is None
    out = None
    for chunk in [loud] * 10 + [quiet] * 20:
        out = seg.feed(chunk) or out
    assert out is not None


def test_meeting_watch_once():
    tz = timezone(timedelta(hours=3))
    now = datetime(2026, 12, 18, 13, 50, tzinfo=tz)
    ev = CalEvent("e1", "Haftalık toplantı", now + timedelta(minutes=8), now + timedelta(minutes=68), location="Zoom")
    far = CalEvent("e2", "Akşam", now + timedelta(hours=3), now + timedelta(hours=4))
    watch = MeetingWatch(10)
    lines = watch.due([ev, far], now)
    assert len(lines) == 1 and "8 dakika" in lines[0] and "Zoom" in lines[0]
    assert watch.due([ev], now + timedelta(minutes=1)) == []


def test_brief_clock():
    claims = []
    clock = BriefClock("08:30", lambda: claims.append(1) or len(claims) == 1)
    assert not clock.due(datetime(2026, 12, 18, 8, 0))
    assert clock.due(datetime(2026, 12, 18, 8, 31))
    assert not clock.due(datetime(2026, 12, 18, 9, 0))
    assert parse_hhmm("25:00") is None and parse_hhmm("7.05") == (7, 5)


def test_redact_config_hides_ha_token():
    data = redact_config(KittConfig(ha_token="secret", telegram_token="t"))
    assert data["ha_token"] == "***" and data["telegram_token"] == "***"


class _Block(SimpleNamespace):
    pass


class FakeMessages:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_anthropic_brain_tool_loop():
    cfg = KittConfig(manager_brain="anthropic", api_model="claude-haiku-5-5", api_tools=True)
    brain = AnthropicBrain(cfg)
    ran = []

    async def runner(name, data):
        ran.append((name, data))
        return "ok: -"

    brain.tool_runner = runner
    final = json.dumps({"kind": "system", "spoken_reply": "Ses yüzde 30.", "system": {"action": "volume_set", "arg": "30"}})
    msgs = FakeMessages([
        _Block(stop_reason="tool_use", content=[_Block(type="tool_use", id="t1", name="run_action", input={"action": "volume_set", "arg": "30"})]),
        _Block(stop_reason="end_turn", content=[_Block(type="text", text=final)]),
    ])
    brain._client = SimpleNamespace(messages=msgs)
    decision = await brain.decide("sesi 30 yap", "", "", [])
    assert ran == [("run_action", {"action": "volume_set", "arg": "30"})]
    assert decision.kind == "direct_reply" and decision.system_action == ""
    assert "tools" in msgs.calls[0]
    assert msgs.calls[1]["messages"][-1]["content"][0]["tool_use_id"] == "t1"


@pytest.mark.asyncio
async def test_anthropic_brain_without_tools_sends_none():
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5"))
    msgs = FakeMessages([_Block(stop_reason="end_turn", content=[_Block(type="text", text='{"kind":"direct_reply","spoken_reply":"Merhaba."}')])])
    brain._client = SimpleNamespace(messages=msgs)
    decision = await brain.decide("selam", "", "", [])
    assert decision.spoken_reply == "Merhaba." and "tools" not in msgs.calls[0]


def test_control_session_notifies_once_and_cancels():
    from kitt.core.control_session import ControlSession

    events = []
    session = ControlSession(lambda: "karr")
    session.subscribe(lambda active, persona: events.append((active, persona)))
    assert not session.cancel()
    with session.running():
        with session.running():
            assert session.cancel()
            assert not session.cancel()
    assert events == [(True, "karr"), (False, "karr")]
    assert session.cancelled
    session.reset()
    assert not session.cancelled


def test_escape_key_filter():
    from kitt.core.esc_watch import LLKHF_INJECTED, VK_ESCAPE, WM_KEYDOWN, is_stop_key

    assert is_stop_key(WM_KEYDOWN, VK_ESCAPE, 0)
    assert not is_stop_key(WM_KEYDOWN, VK_ESCAPE, LLKHF_INJECTED)
    assert not is_stop_key(0x0101, VK_ESCAPE, 0)
    assert not is_stop_key(WM_KEYDOWN, 0x41, 0)


@pytest.mark.asyncio
async def test_escape_stops_sequence_mid_way(tmp_path):
    asst, _, _, log = make_assistant(tmp_path)
    states = []
    asst.session.subscribe(lambda active, persona: states.append(active))
    original = asst.runner

    async def runner(action, arg):
        result = await original(action, arg)
        if action == "window_min":
            asst.session.cancel()
        return result

    asst.runner = runner
    ok, msg = await asst.run_sequence([("window_focus", "chrome"), ("window_min", "chrome"), ("window_max", "chrome")])
    assert not ok and "Durduruldu" in msg
    assert ("window_max", "chrome") not in log
    assert states[0] is True and states[-1] is False
    ok, msg = await asst.run("window_focus", "chrome")
    assert not ok
    asst.session.reset()
    assert (await asst.run("window_focus", "chrome"))[0]


@pytest.mark.asyncio
async def test_escape_clears_pending_confirmation(tmp_path):
    asst, *_ = make_assistant(tmp_path)
    asst.session.on_cancel(asst.confirm.clear)
    with asst.session.running():
        await asst.run_sequence([("window_focus", "chrome"), ("shutdown", "")])
        assert asst.confirm.has_pending()
        asst.session.cancel()
    assert not asst.confirm.has_pending()


def test_typing_stops_when_cancelled():
    from kitt.core.screen_control import Win32Input

    sent = []
    flag = {"stop": False}
    backend = Win32Input(lambda: flag["stop"])

    def fake_send(code):
        sent.append(code)
        if len(sent) == 2:
            flag["stop"] = True

    backend._send_unicode = fake_send
    backend.type_text("merhaba")
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_capture_guard_wraps_grab(tmp_path):
    calls = []

    async def ask():
        return "once"

    async def on_look(path, q):
        return ""

    def fake_grab(path):
        calls.append("grab")
        Path(path).write_bytes(b"png")
        return ScreenMap(1.0, 0, 0)

    sc = ScreenControl(ask, on_look, grab_fn=fake_grab, capture_guard=lambda hidden: calls.append(hidden))
    await sc.look("")
    assert calls == [True, "grab", False]


@pytest.mark.asyncio
async def test_anthropic_brain_stops_tool_loop():
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5", api_tools=True))

    async def runner(name, data):
        return "ok: -"

    brain.tool_runner = runner
    brain.stop_check = lambda: True
    msgs = FakeMessages([
        _Block(stop_reason="tool_use", content=[_Block(type="tool_use", id="t1", name="run_action", input={"action": "window_min", "arg": "x"})]),
    ])
    brain._client = SimpleNamespace(messages=msgs)
    decision = await brain.decide("küçült", "", "", [])
    assert decision.spoken_reply == "Durdurdum." and len(msgs.calls) == 1
