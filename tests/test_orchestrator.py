import asyncio

import pytest

from kitt.agents.manager import AgentManager
from kitt.brain.obsidian import ObsidianContextReader
from kitt.brain.providers import BrainDecision, BrainProvider, DispatchSpec
from kitt.config import KittConfig
from kitt.core.events import EventBus, KittState
from kitt.core.orchestrator import KittOrchestrator
from kitt.core.safety import ApprovalGate


class FakeBrain(BrainProvider):
    def __init__(self, decision: BrainDecision) -> None:
        super().__init__(KittConfig())
        self._decision = decision

    async def decide(self, user_text, vault_context, active_tasks_summary, enabled_agents, history="", attachments=None):
        return self._decision


@pytest.mark.asyncio
async def test_orchestrator_dispatch_and_state_transitions(tmp_path):
    cfg = KittConfig(obsidian_vault_path=str(tmp_path), watchdog_seconds=10.0)
    bus = EventBus()
    seen_states = []
    bus.subscribe_state(lambda s, d: seen_states.append(s))
    mgr = AgentManager(
        cfg,
        bus,
        on_notify=lambda m, o: None,
        sessions_path=tmp_path / "sessions.json",
        shim_dir=tmp_path / "shims",
    )

    async def quick_runner(prompt, cwd, session_id, on_chunk):
        return ("all green", "s1")

    mgr.register_runner("antigravity", quick_runner)
    brain = FakeBrain(
        BrainDecision(
            kind="dispatch",
            spoken_reply="Testleri başlattım.",
            tasks=[DispatchSpec(agent="antigravity", project_path=str(tmp_path), prompt="pytest")],
        )
    )
    orch = KittOrchestrator(
        cfg=cfg,
        bus=bus,
        brain=brain,
        obsidian=ObsidianContextReader(tmp_path),
        agents=mgr,
        approval_gate=ApprovalGate(),
    )
    resp = await orch.handle_input("testleri koştur", origin="telegram")
    assert resp.origin == "telegram"
    assert "Testleri başlattım" in resp.spoken_text
    assert KittState.SEARCHING in seen_states
    assert KittState.THINKING in seen_states
    await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_orchestrator_blocks_delete_and_gates_push(tmp_path):
    cfg = KittConfig(obsidian_vault_path=str(tmp_path), watchdog_seconds=10.0)
    bus = EventBus()
    gate = ApprovalGate()
    approval_requests = []

    mgr = AgentManager(
        cfg,
        bus,
        on_notify=lambda m, o: None,
        sessions_path=tmp_path / "sessions.json",
        shim_dir=tmp_path / "shims",
    )

    brain_del = FakeBrain(
        BrainDecision(
            kind="dispatch",
            spoken_reply="Siliyorum.",
            tasks=[DispatchSpec(agent="antigravity", project_path=str(tmp_path), prompt="rm -rf old")],
        )
    )
    orch_del = KittOrchestrator(
        cfg=cfg,
        bus=bus,
        brain=brain_del,
        obsidian=ObsidianContextReader(tmp_path),
        agents=mgr,
        approval_gate=gate,
    )
    resp_del = await orch_del.handle_input("eskiyi sil", origin="telegram")
    assert "_silinecekler" in resp_del.spoken_text

    brain_push = FakeBrain(
        BrainDecision(
            kind="dispatch",
            spoken_reply="Pushluyorum.",
            tasks=[DispatchSpec(agent="antigravity", project_path=str(tmp_path), prompt="git push origin main")],
        )
    )
    orch_push = KittOrchestrator(
        cfg=cfg,
        bus=bus,
        brain=brain_push,
        obsidian=ObsidianContextReader(tmp_path),
        agents=mgr,
        approval_gate=gate,
        on_approval_request=lambda req_id, summary: approval_requests.append((req_id, summary)),
    )

    async def deny_soon():
        while not gate.pending_ids():
            await asyncio.sleep(0.01)
        for rid in gate.pending_ids():
            gate.resolve(rid, False)

    asyncio.create_task(deny_soon())
    resp_push = await orch_push.handle_input("pushla", origin="telegram")
    assert len(approval_requests) == 1
    assert "iptal" in resp_push.spoken_text.lower() or "reddedildi" in resp_push.spoken_text.lower()


@pytest.mark.asyncio
async def test_orchestrator_feeds_recent_turns_to_brain(tmp_path):
    cfg = KittConfig(obsidian_vault_path=str(tmp_path))
    seen_history = []

    class RecordingBrain(BrainProvider):
        def __init__(self) -> None:
            super().__init__(KittConfig())
            self.n = 0

        async def decide(self, user_text, vault_context, active_tasks_summary, enabled_agents, history="", attachments=None):
            self.n += 1
            seen_history.append(history)
            return BrainDecision(kind="direct_reply", spoken_reply=f"yanit {self.n}")

    mgr = AgentManager(
        cfg,
        EventBus(),
        on_notify=lambda m, o: None,
        sessions_path=tmp_path / "sessions.json",
        shim_dir=tmp_path / "shims",
    )
    orch = KittOrchestrator(
        cfg=cfg,
        bus=EventBus(),
        brain=RecordingBrain(),
        obsidian=ObsidianContextReader(tmp_path),
        agents=mgr,
        approval_gate=ApprovalGate(),
        history_turns=2,
    )
    for text in ("bir", "iki", "uc", "dort"):
        await orch.handle_input(text)
    assert seen_history[0] == ""
    assert "Kullanıcı: bir\nK.I.T.T.: yanit 1" in seen_history[1]
    assert "Kullanıcı: bir" in seen_history[2] and "Kullanıcı: iki" in seen_history[2]
    assert "Kullanıcı: bir" not in seen_history[3] and "Kullanıcı: uc" in seen_history[3]
    orch.clear_history()
    assert orch.history_block() == ""


def test_bus_wake_boots_only_from_rest():
    bus = EventBus()
    seen = []
    bus.subscribe_state(lambda st, d: seen.append(st))
    bus.set_state(KittState.IDLE, "")
    bus.wake("telegram")
    bus.set_state(KittState.THINKING, "x")
    bus.wake("telegram")
    assert seen == [KittState.IDLE, KittState.BOOT, KittState.THINKING]


def test_brain_panels_list_is_parsed_and_limited() -> None:
    from kitt.brain.providers import parse_brain_decision

    raw = (
        '{"kind":"direct_reply","spoken_reply":"Rain later.","panels":['
        '{"action":"weather_show","arg":"Lisbon"},{"action":"lock","arg":""},'
        '{"action":"map_show","arg":"A -> B"},{"action":"panel_show","arg":"system"},{"action":"panel_show","arg":"media"}]}'
    )
    d = parse_brain_decision(raw)
    assert d.panels == [("weather_show", "Lisbon"), ("map_show", "A -> B"), ("panel_show", "system")]
    assert parse_brain_decision('{"kind":"direct_reply","spoken_reply":"hi","panels":"x"}').panels == []


@pytest.mark.asyncio
async def test_orchestrator_opens_panels_with_any_reply(tmp_path):
    cfg = KittConfig(obsidian_vault_path=str(tmp_path))
    bus = EventBus()
    mgr = AgentManager(cfg, bus, on_notify=lambda m, o: None, sessions_path=tmp_path / "s.json", shim_dir=tmp_path / "shims")
    opened = []

    async def on_action(action, arg):
        opened.append((action, arg))
        return True, ""

    brain = FakeBrain(BrainDecision(kind="direct_reply", spoken_reply="Here it is.", panels=[("weather_show", "Lisbon"), ("panel_show", "system")]))
    orch = KittOrchestrator(
        cfg=cfg, bus=bus, brain=brain, obsidian=ObsidianContextReader(tmp_path), agents=mgr,
        approval_gate=ApprovalGate(), on_system_action=on_action,
    )
    resp = await orch.handle_input("is it going to rain in lisbon", origin="desktop")
    assert resp.spoken_text == "Here it is."
    assert opened == [("weather_show", "Lisbon"), ("panel_show", "system")]


@pytest.mark.asyncio
async def test_orchestrator_adds_hinted_panels_once(tmp_path):
    cfg = KittConfig(obsidian_vault_path=str(tmp_path))
    bus = EventBus()
    mgr = AgentManager(cfg, bus, on_notify=lambda m, o: None, sessions_path=tmp_path / "s.json", shim_dir=tmp_path / "shims")
    opened = []

    async def on_action(action, arg):
        opened.append((action, arg))
        return True, ""

    def hints(text):
        return [("calendar_show", "yarin")] if "free" in text else []

    def make(decision):
        return KittOrchestrator(
            cfg=cfg, bus=bus, brain=FakeBrain(decision), obsidian=ObsidianContextReader(tmp_path), agents=mgr,
            approval_gate=ApprovalGate(), on_system_action=on_action, panel_hints=hints,
        )

    await make(BrainDecision(kind="direct_reply", spoken_reply="Free.", panels=[("weather_show", "")])).handle_input("am i free tomorrow")
    assert opened == [("weather_show", ""), ("calendar_show", "yarin")]
    opened.clear()
    await make(BrainDecision(kind="direct_reply", spoken_reply="Free.", panels=[("calendar_show", "2026-12-18")])).handle_input("am i free tomorrow")
    assert opened == [("calendar_show", "2026-12-18")]
    opened.clear()
    await make(BrainDecision(kind="system", spoken_reply="", system_action="calendar_add", system_arg="x")).handle_input("free slot, add lunch")
    assert opened == [("calendar_add", "x")]
    opened.clear()
    await make(BrainDecision(kind="direct_reply", spoken_reply="Hi.")).handle_input("hello")
    assert opened == []
