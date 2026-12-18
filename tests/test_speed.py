import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import kitt.core.orchestrator as orch_mod
from kitt.agents.manager import AgentManager
from kitt.brain.obsidian import ObsidianContextReader
from kitt.brain.providers import CONFIRM_PREFIX, AnthropicBrain
from kitt.brain.vault_search import VaultSearch
from kitt.config import KittConfig
from kitt.core.calendar_actions import CalendarActions
from kitt.core.confirm import ConfirmGate
from kitt.core.control_session import ControlSession
from kitt.core.esc_watch import EscWatcher
from kitt.core.events import EventBus
from kitt.core.gcal import CalEvent
from kitt.core.i18n import set_language
from kitt.core.orchestrator import KittOrchestrator
from kitt.core.proactive import BriefClock, MeetingWatch, UpcomingEvents
from kitt.core.safety import ApprovalGate
from kitt.voice.audio import WAKE_SILENCE_S, MicRecorder
from kitt.voice.wake_word import WakeWordListener, split_wake

TZ = timezone(timedelta(hours=3))
NOW = datetime(2026, 12, 18, 9, 0, tzinfo=TZ)


@pytest.fixture(autouse=True)
def _turkish():
    set_language("tr")
    yield
    set_language("tr")


def test_silence_floor_survives_speech_from_the_start():
    rec = MicRecorder(silence_s=WAKE_SILENCE_S)
    rec._chunk_seconds = 0.064
    window = int(WAKE_SILENCE_S / 0.064)
    rec._rms_history = [0.05] * 30 + [0.003] * window
    assert rec._silence_reached()
    rec._rms_history = [0.05] * 30 + [0.003] * (window - 3) + [0.05] * 3
    assert not rec._silence_reached()


def test_split_wake_keeps_the_command():
    assert split_wake("Hey KITT, ışıkları kapat.") == ("kitt", "ışıkları kapat")
    assert split_wake("KARR") == ("karr", "")
    assert split_wake("kitap okuyorum") == ("", "")


def test_wake_listener_transcribes_off_the_mic_thread():
    gate = threading.Event()
    heard = []
    done = threading.Event()

    def transcribe(path):
        gate.wait(2.0)
        return "kitt saat kaç"

    def frames(stop):
        loud = b"\xff\x3f" * 1024
        quiet = b"\x00\x00" * 1024
        for _ in range(3):
            for _ in range(12):
                yield loud
            for _ in range(12):
                yield quiet
        gate.set()

    def on_wake(persona, command):
        heard.append((persona, command))
        done.set()

    started = time.monotonic()
    listener = WakeWordListener(transcribe, on_wake, frames=frames)
    listener.start()
    assert done.wait(3.0)
    listener.stop()
    assert time.monotonic() - started < 2.5
    assert heard[0] == ("kitt", "saat kaç")


def test_default_api_model_is_fast():
    assert KittConfig().api_model == "claude-haiku-5-5"


def test_vault_search_rescans_on_ttl_and_prunes_skipped_dirs(tmp_path):
    (tmp_path / ".obsidian").mkdir()
    for i in range(5):
        (tmp_path / ".obsidian" / f"x{i}.md").write_text("# Garaj\nkapı", encoding="utf-8")
    (tmp_path / "Ev.md").write_text("# Garaj\nGaraj kapısı açık.", encoding="utf-8")
    now = [0.0]
    vs = VaultSearch(tmp_path, max_files=1, rescan_s=30.0, clock=lambda: now[0])
    assert [c.note for c in vs.search("garaj kapısı")] == ["Ev"]
    (tmp_path / "Ev.md").unlink()
    assert vs.search("garaj kapısı")
    now[0] = 31.0
    assert vs.search("garaj kapısı") == []


class SlowCalendar:
    connected = True

    def __init__(self):
        self.calls = 0

    def list_events(self, start, end, limit=50):
        self.calls += 1
        return [CalEvent(f"c{self.calls}", "Toplantı", NOW + timedelta(hours=1), NOW + timedelta(hours=2))]


@pytest.mark.asyncio
async def test_calendar_context_serves_stale_and_refreshes_in_background():
    cal = SlowCalendar()
    now = [0.0]
    act = CalendarActions(cal, lambda _p: None, now=lambda: NOW, clock=lambda: now[0], cache_seconds=300.0)
    first = await act.context_block()
    assert "[c1]" in first
    now[0] = 400.0
    assert await act.context_block() == first
    await asyncio.sleep(0.05)
    assert "[c2]" in await act.context_block()
    seen = []
    act.listeners.append(lambda: seen.append(1))
    act.invalidate()
    assert seen == [1]


def test_upcoming_events_refresh_rules():
    now = [0.0]
    up = UpcomingEvents(refresh_s=300.0, clock=lambda: now[0])
    assert up.stale(NOW)
    up.store([], NOW + timedelta(minutes=40))
    assert not up.stale(NOW + timedelta(minutes=11))
    assert up.stale(NOW + timedelta(minutes=41))
    now[0] = 301.0
    assert up.stale(NOW + timedelta(minutes=11))
    now[0] = 0.0
    up.store([], NOW + timedelta(minutes=40))
    up.invalidate()
    assert up.stale(NOW)


class FixedBrain:
    async def decide(self, *a, **k):
        raise AssertionError


@pytest.mark.asyncio
async def test_slow_weather_does_not_hold_the_reply(tmp_path, monkeypatch):
    monkeypatch.setattr(orch_mod, "PANEL_WAIT_S", 0.05)
    cfg = KittConfig(obsidian_vault_path=str(tmp_path))
    bus = EventBus()
    mgr = AgentManager(cfg, bus, on_notify=lambda m, o: None, sessions_path=tmp_path / "s.json", shim_dir=tmp_path / "sh")
    done = asyncio.Event()

    async def on_action(action, arg):
        if action == "weather_show":
            await asyncio.sleep(0.3)
            done.set()
            return True, "Hava 12 derece."
        return True, "Sistem: iyi."

    orch = KittOrchestrator(
        cfg=cfg, bus=bus, brain=FixedBrain(), obsidian=ObsidianContextReader(tmp_path), agents=mgr,
        approval_gate=ApprovalGate(), on_system_action=on_action,
    )
    started = time.monotonic()
    await orch._open_panels([("weather_show", "İstanbul"), ("panel_show", "system")])
    assert time.monotonic() - started < 0.2
    assert orch._facts == ["Sistem: iyi."]
    await asyncio.wait_for(done.wait(), 1.0)


def test_control_session_holds_between_tool_rounds():
    events = []
    session = ControlSession()
    session.subscribe(lambda active, persona: events.append(active))
    with session.holding():
        with session.running():
            pass
        assert session.active
        with session.running():
            pass
        assert session.cancel()
    assert events == [True, False]
    assert not session.active
    with session.holding():
        assert not session.active
    assert events == [True, False]


class _Block(SimpleNamespace):
    pass


class FakeMessages:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def _tool(tid, action):
    return _Block(stop_reason="tool_use", content=[_Block(type="tool_use", id=tid, name="run_action", input={"action": action, "arg": "x"})])


@pytest.mark.asyncio
async def test_brain_keeps_one_scope_and_relays_confirmation():
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5", api_tools=True))
    scopes = []

    class Scope:
        def __enter__(self):
            scopes.append("in")

        def __exit__(self, *a):
            scopes.append("out")

    replies = iter(["ok: -", CONFIRM_PREFIX + "Emin misin: kapat?"])

    async def runner(name, data):
        return next(replies)

    brain.tool_runner = runner
    brain.tool_scope = Scope
    msgs = FakeMessages([_tool("t1", "window_min"), _tool("t2", "app_close")])
    brain._client = SimpleNamespace(messages=msgs)
    decision = await brain.decide("kapat", "", "", [])
    assert decision.spoken_reply == "Emin misin: kapat?"
    assert scopes == ["in", "out"] and len(msgs.calls) == 2


def test_confirm_gate_counts_questions():
    gate = ConfirmGate()

    async def run():
        return True, ""

    gate.ask("kapat", run)
    gate.ask("sil", run)
    assert gate.serial == 2


def test_closed_esc_watcher_never_starts():
    watcher = EscWatcher(lambda: None)
    watcher.close()
    watcher.arm()
    assert watcher._thread is None and not watcher.armed


def test_meeting_watch_prunes_by_date_and_brief_window():
    ev = CalEvent("e1", "Toplantı", NOW + timedelta(minutes=5), NOW + timedelta(minutes=65))
    watch = MeetingWatch(10)
    assert len(watch.due([ev], NOW)) == 1
    assert watch.due([ev], NOW + timedelta(minutes=1)) == []
    watch.due([], NOW + timedelta(hours=2))
    assert watch._told == {}
    clock = BriefClock("08:30", lambda: True)
    assert clock.due(datetime(2026, 12, 18, 9, 0))
    assert not clock.due(datetime(2026, 12, 18, 23, 0))
    assert not clock.due(datetime(2026, 12, 18, 8, 0))


def test_snapshot_is_small_jpeg(tmp_path, monkeypatch):
    from PIL import Image, ImageGrab

    from kitt.core.screen_control import grab

    monkeypatch.setattr(ImageGrab, "grab", lambda **k: Image.new("RGBA", (2560, 1440), (10, 20, 30, 255)))
    out = tmp_path / "s.jpg"
    shot = grab(out)
    data = out.read_bytes()
    assert data[:2] == b"\xff\xd8" and shot.scale == 2.0
    png = tmp_path / "s.png"
    assert grab(png).scale == 2560 / 1920 and png.read_bytes()[:4] == b"\x89PNG"
