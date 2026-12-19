import asyncio
import math
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from kitt.agents.manager import AgentManager
from kitt.brain.obsidian import ObsidianContextReader
from kitt.brain.providers import AnthropicBrain, BrainDecision
from kitt.brain.reply_stream import SpokenReplyStream
from kitt.config import KittConfig
from kitt.core.active_window import MAX_AGE_S, ActiveWindow, deictic_steps, deictic_verb
from kitt.core.control_session import ControlSession
from kitt.core.events import EventBus, KittState
from kitt.core.i18n import EN, language, set_language
from kitt.core.orchestrator import KittOrchestrator
from kitt.core.safety import ApprovalGate
from kitt.core.step_labels import MAX_STEP_CHARS, elide, step_label
from kitt.core.waiting import SpeechFeed, pipelined, unspoken
from kitt.core.windows import WindowControl, WindowInfo
from kitt.ui.orb_motion import GAZE_DEADZONE_PX, OrbMotion, gaze_target
from kitt.voice.wake_word import BARGE_RMS, PhraseSegmenter, WakeWordListener, is_echo, is_stop_command

from tests.test_pc_control import make_assistant

WORD = WindowInfo(42, "Rapor.docx - Word", "WINWORD.EXE")


@pytest.fixture(autouse=True)
def _turkish():
    before = language()
    set_language("tr")
    yield
    set_language(before)


def _run_motion(motion, seconds, state, amp=0.0, cursor=None, radius=100.0, dt=1 / 60):
    trace = []
    for _ in range(int(seconds / dt)):
        motion.step(dt, state, amp, cursor, radius)
        trace.append(motion.pulse)
    return trace


def test_orb_pulse_follows_voice_and_falls_back():
    motion = OrbMotion()
    _run_motion(motion, 0.5, KittState.SPEAKING, amp=0.5)
    assert motion.pulse > 0.75
    _run_motion(motion, 0.8, KittState.SPEAKING, amp=0.0)
    assert motion.pulse < 0.05
    _run_motion(motion, 0.5, KittState.LISTENING, amp=2.0)
    assert motion.pulse <= 1.0


def test_orb_breathes_faster_and_deeper_while_thinking():
    idle = _run_motion(OrbMotion(), 6.0, KittState.IDLE)
    think = _run_motion(OrbMotion(), 6.0, KittState.THINKING)
    assert max(idle[60:]) < 0.32 and max(think[60:]) > 0.45

    def crossings(trace):
        mid = (max(trace[60:]) + min(trace[60:])) / 2
        return sum(1 for a, b in zip(trace[60:], trace[61:]) if a < mid <= b)

    assert crossings(think) >= 3 * crossings(idle) > 0
    assert min(think) >= 0.0


def test_orb_breath_survives_huge_frame_gaps():
    motion = OrbMotion()
    for _ in range(50):
        motion.step(5.0, KittState.THINKING, 0.0, None, 100.0)
        assert 0.0 <= motion.pulse <= 0.56


def test_gaze_points_at_cursor_with_screen_y_flipped():
    gx, gy = gaze_target(500.0, -500.0, 100.0)
    assert gx > 0 and gy > 0
    assert math.isclose(gx, gy)
    assert gaze_target(GAZE_DEADZONE_PX - 1, 0.0, 10.0) == (0.0, 0.0)
    assert gaze_target(30.0, 0.0, 100.0) == (0.0, 0.0)
    assert gaze_target(5000.0, 0.0, 100.0) == (0.0, 0.0)
    near, _ = gaze_target(300.0, 0.0, 100.0)
    far, _ = gaze_target(900.0, 0.0, 100.0)
    assert 0 < near < far <= 1.0


def test_gaze_eases_toward_cursor_and_rests_while_speaking():
    motion = OrbMotion()
    motion.step(1 / 60, KittState.IDLE, 0.0, (800.0, 0.0), 100.0)
    first = motion.gaze[0]
    assert 0 < first < 0.2
    _run_motion(motion, 2.0, KittState.IDLE, cursor=(800.0, 0.0))
    settled = motion.gaze[0]
    assert settled > 0.7
    _run_motion(motion, 2.0, KittState.SPEAKING, cursor=(800.0, 0.0))
    assert abs(motion.gaze[0]) < 0.01
    _run_motion(motion, 2.0, KittState.IDLE, cursor=None)
    assert motion.gaze == pytest.approx((0.0, 0.0), abs=0.01)


def test_orb_shader_declares_the_new_uniforms():
    src = Path("kitt/ui/orb.frag").read_text(encoding="utf-8")
    assert "uniform float u_pulse;" in src and "uniform vec2 u_gaze;" in src
    assert "u_gaze" in src.split("void main")[1] and "u_pulse" in src.split("void main")[1]


def test_step_labels_read_like_live_status():
    assert step_label("open_app", "chrome") == "Chrome açılıyor…"
    assert step_label("window_snap", "spotify sol") == "Spotify sol yerleştiriliyor…"
    assert step_label("key_combo", "ctrl+s") == "Ctrl+s tuşlanıyor…"
    assert step_label("type_text", "çok gizli bir metin") == "Yazılıyor…"
    assert step_label("routine_run", "sabah|x") == "Sabah rutini çalışıyor…"
    assert step_label("open_app", "") == "open_app çalışıyor…"
    assert step_label("", "") == ""
    long = step_label("window_focus", "a" * 200)
    assert len(long) == MAX_STEP_CHARS and long.endswith("…")
    assert elide("  kısa   metin ") == "kısa metin"


def test_step_labels_have_english():
    set_language("en")
    assert step_label("open_app", "chrome") == "Opening Chrome…"
    assert step_label("screen_look") == "Looking at the screen…"
    turkish = re.compile("[çğıöşüÇĞİÖŞÜ]")
    for key in [k for k in EN if k.endswith("…")]:
        assert not turkish.search(EN[key])


def test_control_session_reports_steps_and_clears_them():
    session = ControlSession()
    seen = []
    session.on_step(seen.append)
    with session.running():
        session.set_step("Chrome açılıyor…")
        session.set_step("Chrome açılıyor…")
        session.set_step("Yazılıyor…")
    assert seen == ["Chrome açılıyor…", "Yazılıyor…", ""]
    assert session.step == ""


@pytest.mark.asyncio
async def test_sequence_announces_each_step_in_order(tmp_path):
    asst, _, _, log = make_assistant(tmp_path)
    seen = []
    asst.session.on_step(seen.append)
    ok, _ = await asst.run_sequence([("window_focus", "chrome"), ("window_min", "spotify"), ("volume_set", "30")])
    assert ok
    assert seen == ["Chrome öne getiriliyor…", "Spotify küçültülüyor…", "Ses ayarlanıyor…", ""]
    assert [a for a, _ in log] == ["window_focus", "window_min", "volume_set"]


@pytest.mark.parametrize(
    "text,verb",
    [
        ("Bunu kaydet", "save"),
        ("KITT bunu kaydet lütfen", "save"),
        ("kaydet bunu", "save"),
        ("save this", "save"),
        ("bunu yenile", "refresh"),
        ("bunu sola yasla", "left"),
        ("Bunu sağa al.", "right"),
        ("bunu küçült", "min"),
        ("bunu kapat", "close"),
        ("notu kaydet", ""),
        ("bunu kaydet ve kapat", ""),
        ("bunu kaydetme", ""),
        ("bunun adı ne", ""),
        ("", ""),
    ],
)
def test_deictic_verbs(text, verb):
    assert deictic_verb(text) == verb


def test_deictic_steps_target_the_active_window():
    assert deictic_steps("bunu kaydet", WORD) == [("window_focus", "WINWORD"), ("key_combo", "ctrl+s")]
    assert deictic_steps("bunu sola yasla", WORD) == [("window_snap", "WINWORD sol")]
    assert deictic_steps("bunu kapat", WORD) == [("window_close", "WINWORD")]
    assert deictic_steps("bunu kaydet", None) is None
    nameless = WindowInfo(7, "Adsız - Not Defteri", "")
    assert deictic_steps("bunu büyüt", nameless) == [("window_max", "Adsız - Not Defteri")]


def test_active_window_tracker_keeps_last_real_window_and_expires():
    probes = iter([WORD, None, WindowInfo(1, "", "x.exe")])
    now = [0.0]
    tracker = ActiveWindow(lambda: next(probes), clock=lambda: now[0])
    assert tracker.refresh() == WORD
    now[0] = 10.0
    assert tracker.refresh() == WORD
    assert tracker.refresh() == WORD
    now[0] = MAX_AGE_S + 1
    assert tracker.current() is None
    assert tracker.context_line() == ""


def test_active_window_survives_a_broken_probe():
    calls = []

    def probe():
        calls.append(1)
        if len(calls) > 1:
            raise OSError("boom")
        return WORD

    tracker = ActiveWindow(probe)
    tracker.refresh()
    assert tracker.refresh() == WORD


def test_context_line_redacts_secrets_and_trims():
    win = WindowInfo(1, "api key sk-ant-api03-" + "x" * 40 + " " + "y" * 200, "chrome.exe")
    tracker = ActiveWindow(lambda: win)
    tracker.refresh()
    line = tracker.context_line()
    assert "chrome" in line and "sk-ant-api03-xxxx" not in line
    assert len(line) < 220


def test_window_control_reports_foreground():
    class Backend:
        def foreground(self):
            return WORD

    assert WindowControl(Backend()).foreground() == WORD
    assert WindowControl(SimpleNamespace()).foreground() is None


class Recorder:
    def __init__(self, decision=None):
        self.decision = decision or BrainDecision(kind="direct_reply", spoken_reply="Beyin yanıtı.")
        self.calls = []
        self.persona = "kitt"

    async def decide(self, user_text, vault_context, *a, **k):
        self.calls.append((user_text, vault_context, k))
        return self.decision


def _orch(tmp_path, brain, **kw):
    cfg = KittConfig(obsidian_vault_path=str(tmp_path))
    bus = EventBus()
    mgr = AgentManager(cfg, bus, on_notify=lambda m, o: None, sessions_path=tmp_path / "s.json", shim_dir=tmp_path / "sh")
    return KittOrchestrator(
        cfg=cfg, bus=bus, brain=brain, obsidian=ObsidianContextReader(tmp_path), agents=mgr,
        approval_gate=ApprovalGate(), **kw,
    )


@pytest.mark.asyncio
async def test_bunu_kaydet_skips_the_brain(tmp_path):
    brain = Recorder()
    ran = []

    async def steps(seq):
        ran.append(seq)
        return True, ""

    async def action(a, b):
        return True, ""

    orch = _orch(
        tmp_path, brain, active_window=ActiveWindow(lambda: WORD), on_steps=steps, on_system_action=action
    )
    resp = await orch.handle_input("KITT, bunu kaydet", origin="desktop")
    assert resp.spoken_text == "Tamam."
    assert ran == [[("window_focus", "WINWORD"), ("key_combo", "ctrl+s")]]
    assert brain.calls == []


@pytest.mark.asyncio
async def test_other_requests_carry_the_active_window_to_the_brain(tmp_path):
    brain = Recorder()

    async def action(a, b):
        return True, ""

    orch = _orch(tmp_path, brain, active_window=ActiveWindow(lambda: WORD), on_system_action=action)
    await orch.handle_input("bu belgede kaç sayfa var")
    ctx = brain.calls[0][1]
    assert "WINWORD" in ctx and "Rapor.docx - Word" in ctx


@pytest.mark.asyncio
async def test_deictic_without_system_actions_goes_to_the_brain(tmp_path):
    brain = Recorder()
    orch = _orch(tmp_path, brain, active_window=ActiveWindow(lambda: WORD))
    resp = await orch.handle_input("bunu kaydet")
    assert resp.spoken_text == "Beyin yanıtı." and len(brain.calls) == 1


@pytest.mark.asyncio
async def test_slow_window_probe_does_not_hold_the_turn(tmp_path, monkeypatch):
    import kitt.core.orchestrator as orch_mod

    monkeypatch.setattr(orch_mod, "CONTEXT_TIMEOUT_S", 0.05)
    brain = Recorder()
    release = threading.Event()

    def probe():
        release.wait(2.0)
        return WORD

    orch = _orch(tmp_path, brain, active_window=ActiveWindow(probe))
    started = time.monotonic()
    await orch.handle_input("merhaba")
    release.set()
    assert time.monotonic() - started < 1.0 and len(brain.calls) == 1


def _feed_all(raw, size=4):
    out = []
    stream = SpokenReplyStream(out.append)
    for i in range(0, len(raw), size):
        stream.feed(raw[i : i + size])
    return out, stream


def test_reply_stream_emits_whole_sentences_as_they_arrive():
    out = []
    stream = SpokenReplyStream(out.append)
    stream.feed('{"kind":"direct_reply","spoken_reply":"Merhaba Alp. Bugün')
    assert out == ["Merhaba Alp."]
    stream.feed(' hava güzel! Yarın')
    assert out == ["Merhaba Alp.", "Bugün hava güzel!"]
    stream.feed(' yağmur var.","panels":[]}')
    assert out[-1] == "Yarın yağmur var." and stream.closed
    assert stream.text == "Merhaba Alp. Bugün hava güzel! Yarın yağmur var."


@pytest.mark.parametrize("size", [1, 2, 3, 5, 7, 64])
def test_reply_stream_decodes_escapes_across_chunk_edges(size):
    raw = '```json\n{"kind":"direct_reply","spoken_reply":"Dosya \\"rapor\\" hazır.\\nSıcaklık 20\\u00b0C. Ters \\\\ çizgi.","x":1}\n```'
    out, stream = _feed_all(raw, size)
    assert " ".join(out) == 'Dosya "rapor" hazır. Sıcaklık 20°C. Ters \\ çizgi.'


def test_reply_stream_stays_silent_for_actions_and_unknown_kinds():
    out, _ = _feed_all('{"kind":"system","spoken_reply":"Kapatıyorum. Tamam.","system_action":"x"}')
    assert out == []
    out, _ = _feed_all('{"spoken_reply":"Önce cevap. Sonra tür.","kind":"direct_reply"}')
    assert out == ["Önce cevap. Sonra tür."]
    out, _ = _feed_all("Düz metin, JSON değil.")
    assert out == []


class _Stream:
    def __init__(self, chunks, final):
        self.chunks = chunks
        self.final = final

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    @property
    def text_stream(self):
        async def gen():
            for chunk in self.chunks:
                await asyncio.sleep(0)
                yield chunk

        return gen()

    async def get_final_message(self):
        return self.final


class StreamingMessages:
    def __init__(self, rounds):
        self.rounds = rounds
        self.created = 0

    def stream(self, **kwargs):
        chunks, final = self.rounds.pop(0)
        return _Stream(chunks, final)

    async def create(self, **kwargs):
        self.created += 1
        raise AssertionError("stream expected")


def _final(text):
    return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


@pytest.mark.asyncio
async def test_brain_streams_sentences_before_the_reply_finishes():
    raw = '{"kind":"direct_reply","spoken_reply":"Bir. İki. Üç.","panels":[]}'
    chunks = [raw[i : i + 2] for i in range(0, len(raw), 2)]
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5"))
    brain._client = SimpleNamespace(messages=StreamingMessages([(chunks, _final(raw))]))
    heard = []
    decision = await brain.decide("say", "", "", [], on_speech=heard.append)
    assert heard == ["Bir.", "İki.", "Üç."]
    assert decision.spoken_reply == "Bir. İki. Üç."


@pytest.mark.asyncio
async def test_brain_without_listener_uses_plain_create():
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5"))
    calls = []

    class Msgs:
        async def create(self, **kwargs):
            calls.append(kwargs)
            return _final('{"kind":"direct_reply","spoken_reply":"Tamam."}')

    brain._client = SimpleNamespace(messages=Msgs())
    decision = await brain.decide("x", "", "", [])
    assert decision.spoken_reply == "Tamam." and len(calls) == 1


@pytest.mark.asyncio
async def test_orchestrator_redacts_streamed_speech(tmp_path):
    class Streamer(Recorder):
        streams_speech = True

        async def decide(self, user_text, vault_context, *a, on_speech=None, **k):
            on_speech("Anahtar sk-ant-api03-" + "q" * 40 + " burada.")
            return BrainDecision(kind="direct_reply", spoken_reply="Bitti.")

    heard = []
    orch = _orch(tmp_path, Streamer())
    await orch.handle_input("x", on_speech=heard.append)
    assert heard and "qqqq" not in heard[0]


@pytest.mark.asyncio
async def test_orchestrator_never_passes_speech_to_brains_that_cannot_stream(tmp_path):
    brain = Recorder()
    orch = _orch(tmp_path, brain)
    await orch.handle_input("x", on_speech=lambda s: None)
    assert "on_speech" not in brain.calls[0][2]


def test_unspoken_returns_only_the_tail():
    assert unspoken("Bir. İki. Üç.", "Bir. İki.") == "Üç."
    assert unspoken("Bir.  İki.", "Bir. İki.") == ""
    assert unspoken("Hata oldu.", "Bir.") is None
    assert unspoken("Bir. İki.", "") == "Bir. İki."


@pytest.mark.asyncio
async def test_pipelined_plays_a_live_feed_while_it_is_filled():
    feed = SpeechFeed()
    played = []

    async def make(item):
        return item.upper()

    async def play(item):
        played.append(item)

    task = asyncio.create_task(pipelined(feed, make, play))
    feed.push("one.")
    for _ in range(50):
        if played:
            break
        await asyncio.sleep(0.01)
    assert played == ["ONE."]
    feed.push("  ")
    feed.push("two.")
    feed.close()
    assert not feed.push("three.")
    assert await asyncio.wait_for(task, 1.0) == 2
    assert played == ["ONE.", "TWO."] and feed.text == "one. two."


@pytest.mark.asyncio
async def test_stopping_a_feed_mid_way_does_not_hang():
    feed = SpeechFeed()
    stop = {"now": False}
    made = []

    async def make(item):
        made.append(item)
        return item

    async def play(item):
        stop["now"] = True

    task = asyncio.create_task(pipelined(feed, make, play, stopped=lambda: stop["now"]))
    feed.push("a.")
    feed.push("b.")
    feed.push("c.")
    assert await asyncio.wait_for(task, 1.0) == 1
    feed.close()


def test_stop_commands():
    for word in ["dur", "Dur!", "sus", "yeter", "stop", "be quiet"]:
        assert is_stop_command(word)
    for word in ["", "durum ne", "durdu mu", "müziği durdur ve kapat"]:
        assert not is_stop_command(word)


def test_echo_filter_tells_own_voice_from_the_user():
    spoken = "Bugün İstanbul'da hava on iki derece, akşam yağmur bekleniyor."
    assert is_echo("kit hava on iki derece akşam", spoken)
    assert not is_echo("KITT dur", spoken)
    assert not is_echo("KITT saat kaç", spoken)
    assert not is_echo("KITT", spoken)
    assert is_echo("kitt", "Ben KITT, buyur.")
    assert not is_echo("KITT hava nasıl", "")


def test_barge_segmenter_ignores_quiet_echo():
    quiet_echo = b"\x00\x06" * 1024
    seg = PhraseSegmenter(BARGE_RMS)
    assert all(seg.feed(quiet_echo) is None for _ in range(60))
    normal = PhraseSegmenter()
    assert any(normal.feed(quiet_echo) is not None for _ in range(60))
    loud = b"\xff\x3f" * 1024
    seg = PhraseSegmenter(BARGE_RMS)
    got = None
    for chunk in [loud] * 10 + [b"\x00\x00" * 1024] * 12:
        got = got or seg.feed(chunk)
    assert got


def _listener_run(transcript, speaking, spoken="", seconds=2.0):
    woke = []
    done = threading.Event()

    def frames(stop):
        loud = b"\xff\x3f" * 1024
        quiet = b"\x00\x00" * 1024
        for _ in range(10):
            yield loud
        for _ in range(14):
            yield quiet
        done.wait(seconds)

    def on_wake(persona, command):
        woke.append((persona, command))
        done.set()

    listener = WakeWordListener(
        lambda p: transcript, on_wake, frames=frames,
        is_speaking=lambda: speaking, echo=lambda: spoken,
    )
    listener.start()
    done.wait(seconds)
    listener.stop()
    return woke


def test_wake_listens_while_kitt_speaks_and_drops_echo():
    spoken = "Hava on iki derece, akşam yağmur var."
    assert _listener_run("KITT dur", True, spoken) == [("kitt", "dur")]
    assert _listener_run("kit hava on iki derece", True, spoken, seconds=0.6) == []
    assert _listener_run("kit hava on iki derece", False, spoken) == [("kitt", "hava on iki derece")]


def test_new_strings_have_english():
    from kitt.core.i18n import t

    set_language("en")
    win = ActiveWindow(lambda: WORD)
    win.refresh()
    line = win.context_line()
    assert line.startswith("The user's active window: WINWORD")
    assert t("{action} çalışıyor…", action="x") == "Running x…"
