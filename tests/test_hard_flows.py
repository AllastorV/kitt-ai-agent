import asyncio
import random
import threading
import time
from types import SimpleNamespace

import pytest

from kitt.agents.manager import AgentManager
from kitt.brain.obsidian import ObsidianContextReader
from kitt.brain.providers import AnthropicBrain, BrainDecision
from kitt.config import KittConfig
from kitt.core.active_window import ActiveWindow
from kitt.core.confirm import CONFIRM_SECONDS, ConfirmGate
from kitt.core.events import EventBus
from kitt.core.i18n import language, set_language
from kitt.core.orchestrator import KittOrchestrator
from kitt.core.safety import ApprovalGate
from kitt.core.screen_control import ScreenControl, ScreenMap
from kitt.core.waiting import unspoken
from kitt.core.windows import WindowInfo
from kitt.voice.wake_word import WakeWordListener, is_stop_command

from tests.test_pc_control import FakeInput, make_assistant


@pytest.fixture(autouse=True)
def _turkish():
    before = language()
    set_language("tr")
    yield
    set_language(before)


class ScriptBrain:
    def __init__(self, decisions=None, delay=None):
        self.decisions = decisions or {}
        self.delay = delay or {}
        self.calls = []
        self.persona = "kitt"

    async def decide(self, user_text, vault_context, *a, **k):
        self.calls.append(user_text)
        await asyncio.sleep(self.delay.get(user_text, 0))
        return self.decisions.get(user_text) or BrainDecision(kind="direct_reply", spoken_reply=f"Yanıt: {user_text}")


def _orch(tmp_path, brain, **kw):
    cfg = KittConfig(obsidian_vault_path=str(tmp_path))
    bus = EventBus()
    mgr = AgentManager(cfg, bus, on_notify=lambda m, o: None, sessions_path=tmp_path / "s.json", shim_dir=tmp_path / "sh")
    return KittOrchestrator(
        cfg=cfg, bus=bus, brain=brain, obsidian=ObsidianContextReader(tmp_path), agents=mgr,
        approval_gate=ApprovalGate(), **kw,
    )


def _screen(fake):
    async def ask():
        return "once"

    async def on_look(path, q):
        return "ok"

    return ScreenControl(ask, on_look, grab_fn=lambda p: ScreenMap(1.0, 0, 0), input_backend=fake)


def _wired(tmp_path, brain, clock=None):
    fake = FakeInput()
    asst, _, _, log = make_assistant(tmp_path, screen=_screen(fake))
    if clock is not None:
        asst.confirm = ConfirmGate(clock)
    steps = []
    asst.session.on_step(steps.append)

    async def confirm(text):
        asst.session.reset()
        return await asst.confirm.resolve(text)

    orch = _orch(
        tmp_path, brain, on_system_action=asst.runner, on_steps=asst.run_sequence, confirm_handler=confirm
    )
    return orch, asst, fake, log, steps


PLAN = BrainDecision(
    kind="system",
    spoken_reply="Hazırlıyorum.",
    steps=[
        ("window_focus", "chrome"),
        ("key_combo", "ctrl+t"),
        ("type_text", "kitt beta"),
        ("window_snap", "chrome sag"),
    ],
)


@pytest.mark.asyncio
async def test_multi_step_plan_stops_at_every_gate_and_resumes_on_yes(tmp_path):
    brain = ScriptBrain({"chrome'da yeni sekme aç, kitt beta yaz, sağa yasla": PLAN})
    orch, asst, fake, log, steps = _wired(tmp_path, brain)

    first = await orch.handle_input("chrome'da yeni sekme aç, kitt beta yaz, sağa yasla")
    assert "Emin misin: ctrl+t tuşlarına basmak?" in first.spoken_text
    assert [a for a, _ in log] == ["window_focus"] and fake.calls == []

    second = await orch.handle_input("evet")
    assert "şu metni yazmak: kitt beta" in second.spoken_text
    assert len(fake.calls) == 1 and fake.calls[0][0] == "keys"

    third = await orch.handle_input("evet")
    assert fake.calls[1] == ("type", "kitt beta")
    assert [a for a, _ in log] == ["window_focus", "window_snap"]
    assert "Emin" not in third.spoken_text
    assert brain.calls == ["chrome'da yeni sekme aç, kitt beta yaz, sağa yasla"]
    shown = [s for s in steps if s]
    assert shown == ["Chrome öne getiriliyor…", "Ctrl+t tuşlanıyor…", "Yazılıyor…", "Chrome sag yerleştiriliyor…"]
    assert steps[-1] == "" and not asst.session.active


@pytest.mark.asyncio
async def test_no_drops_the_rest_of_the_plan(tmp_path):
    brain = ScriptBrain({"plan": PLAN})
    orch, asst, fake, log, _ = _wired(tmp_path, brain)
    await orch.handle_input("plan")
    resp = await orch.handle_input("hayır")
    assert resp.spoken_text == "Vazgeçildi."
    assert await orch.handle_input("evet") is not None
    assert fake.calls == [] and [a for a, _ in log] == ["window_focus"]
    assert brain.calls == ["plan", "evet"]


@pytest.mark.asyncio
async def test_unrelated_question_keeps_the_pending_gate(tmp_path):
    brain = ScriptBrain({"plan": PLAN})
    orch, asst, fake, log, _ = _wired(tmp_path, brain)
    await orch.handle_input("plan")
    resp = await orch.handle_input("saat kaç")
    assert resp.spoken_text == "Yanıt: saat kaç"
    await orch.handle_input("evet")
    assert fake.calls and fake.calls[0][0] == "keys"


@pytest.mark.asyncio
async def test_expired_confirmation_never_fires(tmp_path):
    now = [0.0]
    brain = ScriptBrain({"plan": PLAN})
    orch, asst, fake, log, _ = _wired(tmp_path, brain, clock=lambda: now[0])
    await orch.handle_input("plan")
    now[0] = CONFIRM_SECONDS + 1
    resp = await orch.handle_input("evet")
    assert resp.spoken_text == "Yanıt: evet"
    assert fake.calls == [] and brain.calls == ["plan", "evet"]


@pytest.mark.asyncio
async def test_escape_mid_sequence_skips_the_rest(tmp_path):
    asst, _, _, log = make_assistant(tmp_path)
    inner = asst.runner
    escape = threading.Event()

    async def slow(action, arg):
        result = await inner(action, arg)
        if action == "window_focus":
            threading.Thread(target=lambda: (asst.session.cancel(), escape.set())).start()
            await asyncio.to_thread(escape.wait, 1.0)
        return result

    asst.runner = slow
    seen = []
    asst.session.subscribe(lambda active, persona: seen.append(active))
    ok, detail = await asst.run_sequence(
        [("window_focus", "chrome"), ("window_min", "spotify"), ("window_max", "code"), ("volume_set", "20")]
    )
    assert not ok
    assert detail == "Durduruldu. 1 adım yapıldı, kalanlar durduruldu."
    assert [a for a, _ in log] == ["window_focus"]
    assert seen == [True, False] and not asst.session.active
    assert not asst.session.cancel()


def _tool(tid, action, arg):
    return SimpleNamespace(
        stop_reason="tool_use",
        content=[SimpleNamespace(type="tool_use", id=tid, name="run_action", input={"action": action, "arg": arg})],
    )


class Messages:
    def __init__(self, responses):
        self.responses = responses
        self.calls = 0

    async def create(self, **kwargs):
        self.calls += 1
        return self.responses.pop(0)


def _tool_brain(asst, responses, on_tool=None):
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5", api_tools=True))
    msgs = Messages(responses)
    brain._client = SimpleNamespace(messages=msgs)
    brain.tool_scope = asst.session.holding
    brain.stop_check = lambda: asst.session.cancelled

    async def runner(name, data):
        ok, detail = await asst.run_sequence([(data["action"], data["arg"])])
        if on_tool is not None:
            on_tool(data["action"])
        return ("ok: " if ok else "error: ") + (detail or "-")

    brain.tool_runner = runner
    return brain, msgs


@pytest.mark.asyncio
async def test_escape_during_tool_loop_ends_the_turn(tmp_path):
    asst, _, _, log = make_assistant(tmp_path)
    seen = []
    asst.session.subscribe(lambda active, persona: seen.append(active))
    brain, msgs = _tool_brain(
        asst,
        [_tool("t1", "window_focus", "chrome"), _tool("t2", "window_close", "chrome")],
        on_tool=lambda action: asst.session.cancel(),
    )
    orch = _orch(tmp_path, brain, on_system_action=asst.runner, on_steps=asst.run_sequence)
    resp = await orch.handle_input("chrome'u bul ve kapat")
    assert resp.spoken_text == "Durdurdum."
    assert msgs.calls == 1 and [a for a, _ in log] == ["window_focus"]
    assert seen == [True, False]


@pytest.mark.asyncio
async def test_overlay_stays_up_across_tool_rounds_and_tracks_steps(tmp_path):
    asst, _, _, log = make_assistant(tmp_path)
    seen, steps = [], []
    asst.session.subscribe(lambda active, persona: seen.append(active))
    asst.session.on_step(steps.append)
    final = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text='{"kind":"direct_reply","spoken_reply":"Hazır."}')],
    )
    brain, msgs = _tool_brain(
        asst,
        [_tool("t1", "window_focus", "chrome"), _tool("t2", "window_snap", "chrome sol"), _tool("t3", "window_max", "code"), final],
    )
    orch = _orch(tmp_path, brain, on_system_action=asst.runner, on_steps=asst.run_sequence)
    resp = await orch.handle_input("çalışma düzenimi kur")
    assert resp.spoken_text == "Hazır."
    assert seen == [True, False]
    assert [s for s in steps if s] == ["Chrome öne getiriliyor…", "Chrome sol yerleştiriliyor…", "Code büyütülüyor…"]
    assert [a for a, _ in log] == ["window_focus", "window_snap", "window_max"]


@pytest.mark.asyncio
async def test_spoken_stop_while_a_task_runs(tmp_path):
    asst, _, _, log = make_assistant(tmp_path)
    inner = asst.runner
    started = threading.Event()
    stopped = threading.Event()

    async def slow(action, arg):
        started.set()
        await asyncio.to_thread(stopped.wait, 2.0)
        return await inner(action, arg)

    asst.runner = slow

    def frames(stop):
        started.wait(2.0)
        for _ in range(10):
            yield b"\xff\x3f" * 1024
        for _ in range(14):
            yield b"\x00\x00" * 1024
        stopped.wait(2.0)

    def on_wake(persona, command):
        if is_stop_command(command):
            asst.session.cancel()
            stopped.set()

    listener = WakeWordListener(
        lambda p: "KITT dur", on_wake, frames=frames,
        is_speaking=lambda: True, echo=lambda: "Pencereleri düzenliyorum.",
    )
    listener.start()
    try:
        ok, detail = await asyncio.wait_for(
            asst.run_sequence([("window_focus", "chrome"), ("window_min", "spotify"), ("window_max", "code")]), 3.0
        )
    finally:
        listener.stop()
    assert stopped.is_set()
    assert not ok and detail.startswith("Durduruldu.")
    assert [a for a, _ in log] == ["window_focus"]
    assert asst.windows._backend.calls == []


@pytest.mark.asyncio
async def test_parallel_turns_keep_their_own_panel_facts(tmp_path):
    decisions = {
        "hava": BrainDecision(kind="direct_reply", spoken_reply="Bakıyorum.", panels=[("weather_show", "İstanbul")]),
        "sistem": BrainDecision(kind="direct_reply", spoken_reply="Bakıyorum.", panels=[("panel_show", "system")]),
    }
    brain = ScriptBrain(decisions, delay={"hava": 0.03})

    async def action(name, arg):
        await asyncio.sleep(0.05 if name == "panel_show" else 0.01)
        return True, "Hava 12 derece." if name == "weather_show" else "CPU yüzde 20."

    orch = _orch(tmp_path, brain, on_system_action=action)
    hava, sistem = await asyncio.gather(orch.handle_input("hava"), orch.handle_input("sistem"))
    assert hava.spoken_text == "Bakıyorum. Hava 12 derece."
    assert sistem.spoken_text == "Bakıyorum. CPU yüzde 20."


@pytest.mark.asyncio
async def test_many_overlapping_turns_answer_the_right_question(tmp_path):
    rng = random.Random(7)
    texts = [f"soru {i}" for i in range(24)]
    brain = ScriptBrain(delay={t: rng.uniform(0, 0.03) for t in texts})
    orch = _orch(tmp_path, brain)
    results = await asyncio.gather(*(orch.handle_input(t) for t in texts))
    assert [r.spoken_text for r in results] == [f"Yanıt: {t}" for t in texts]
    assert len(orch.history_block().splitlines()) == 2 * min(len(texts), 8)


@pytest.mark.asyncio
async def test_window_shortcut_runs_while_another_turn_thinks(tmp_path):
    word = WindowInfo(9, "Rapor.docx - Word", "WINWORD.EXE")
    brain = ScriptBrain(delay={"uzun bir analiz yap": 0.2})
    ran = []

    async def steps(seq):
        ran.append(seq)
        return True, ""

    async def action(a, b):
        return True, ""

    orch = _orch(tmp_path, brain, on_system_action=action, on_steps=steps, active_window=ActiveWindow(lambda: word))
    slow = asyncio.create_task(orch.handle_input("uzun bir analiz yap"))
    await asyncio.sleep(0.01)
    started = time.monotonic()
    quick = await orch.handle_input("bunu kaydet")
    assert time.monotonic() - started < 0.15
    assert quick.spoken_text == "Tamam." and not slow.done()
    assert (await slow).spoken_text == "Yanıt: uzun bir analiz yap"
    assert ran == [[("window_focus", "WINWORD"), ("key_combo", "ctrl+s")]]


class _Stream:
    def __init__(self, chunks, final):
        self.chunks, self.final = chunks, final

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


class StreamRounds:
    def __init__(self, rounds):
        self.rounds = rounds

    def stream(self, **kwargs):
        chunks, final = self.rounds.pop(0)
        return _Stream(chunks, final)


@pytest.mark.asyncio
async def test_streamed_reply_after_tools_with_panel_fact_tail(tmp_path):
    asst, _, _, log = make_assistant(tmp_path)
    raw = '{"kind":"direct_reply","spoken_reply":"Pencereyi öne aldım. Hava paneli açık.","panels":[{"action":"weather_show","arg":"İstanbul"}]}'
    tool_round = SimpleNamespace(
        stop_reason="tool_use",
        content=[SimpleNamespace(type="tool_use", id="t1", name="run_action", input={"action": "window_focus", "arg": "chrome"})],
    )
    final = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=raw)])
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5", api_tools=True))
    brain._client = SimpleNamespace(
        messages=StreamRounds([(["Önce pencereye bakayım."], tool_round), ([raw[i : i + 3] for i in range(0, len(raw), 3)], final)])
    )
    brain.tool_scope = asst.session.holding

    async def runner(name, data):
        ok, detail = await asst.run_sequence([(data["action"], data["arg"])])
        return "ok: -" if ok else "error"

    brain.tool_runner = runner

    async def action(name, arg):
        return True, "Hava 12 derece."

    orch = _orch(tmp_path, brain, on_system_action=action, on_steps=asst.run_sequence)
    heard = []
    resp = await orch.handle_input("chrome'u öne al, hava nasıl", origin="desktop", on_speech=heard.append)
    assert heard == ["Pencereyi öne aldım.", "Hava paneli açık."]
    assert resp.spoken_text == "Pencereyi öne aldım. Hava paneli açık. Hava 12 derece."
    assert unspoken(resp.spoken_text, " ".join(heard)) == "Hava 12 derece."
    assert [a for a, _ in log] == ["window_focus"]
