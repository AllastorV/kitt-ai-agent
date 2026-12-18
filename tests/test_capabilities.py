import json
from datetime import datetime

import pytest

from kitt.agents.manager import AgentManager, summarize_agent_output
from kitt.brain.obsidian import ObsidianContextReader
from kitt.brain.providers import BrainDecision, BrainProvider, build_brain_prompt, parse_brain_decision
from kitt.channels.telegram_bot import inbox_name
from kitt.config import KittConfig
from kitt.core.events import EventBus, KittState
from kitt.core.focus import FocusMode
from kitt.core.memory import ConversationLog
from kitt.core.orchestrator import KittOrchestrator
from kitt.core.safety import ApprovalGate
from kitt.core.system_actions import SystemActions


def test_conversation_log_appends_markdown_and_reloads_recent_turns(tmp_path):
    log = ConversationLog(tmp_path)
    log.append("dün neyde kaldık", "Blender eklentisinde.", "desktop", datetime(2026, 12, 16, 22, 5))
    path = log.append("satır\nkırık", "Tamam.", "telegram", datetime(2026, 12, 17, 9, 0))
    text = path.read_text(encoding="utf-8")
    assert path.name == "2026-12-17.md"
    assert "[[Projeler]]" in text and "### 09:00 · telegram" in text
    assert "**Kullanıcı:** satır kırık" in text
    assert log.recent_turns(5) == [("dün neyde kaldık", "Blender eklentisinde."), ("satır kırık", "Tamam.")]
    assert log.recent_turns(1) == [("satır kırık", "Tamam.")]
    assert ConversationLog(tmp_path / "yok").append("a", "b", "x") is None


def test_system_actions_whitelist():
    keys, opened, copied, locked = [], [], [], []
    sa = SystemActions(
        {"Not Defteri": "notepad.exe"},
        press_vk=keys.append,
        lock=lambda: locked.append(1),
        open_target=opened.append,
        copy=copied.append,
    )
    assert sa.run("media_play_pause") == (True, "")
    assert sa.run("volume_up") == (True, "") and keys.count(0xAF) == 5
    assert sa.run("open_app", "not defteri") == (True, "")
    assert sa.run("open_app", "cmd")[0] is False
    assert sa.run("open_url", "https://example.com") == (True, "")
    assert sa.run("open_url", "file:///C:/Windows/system32/cmd.exe")[0] is False
    assert sa.run("clipboard", "merhaba") == (True, "") and copied == ["merhaba"]
    assert sa.run("lock") == (True, "") and locked == [1]
    assert sa.run("shutdown")[0] is False
    assert opened == ["notepad.exe", "https://example.com"]


def test_focus_mode_holds_and_reports():
    now = [0.0]
    fm = FocusMode(clock=lambda: now[0])
    assert fm.start(25) == 25 and fm.active
    fm.hold("Görev a bitti")
    now[0] = 25 * 60.0
    report, held = fm.stop()
    assert "25 dakika" in report and "1 bildirim" in report
    assert held == ["Görev a bitti"] and not fm.active
    assert fm.stop()[0] == "Takip modu zaten kapalı."
    assert fm.start(0) == 1.0


def test_summarize_agent_output_prefers_stream_json_result():
    raw = '{"type":"system"}\n{"type":"result","result":"3 dosya düzeltildi.","session_id":"s"}\n'
    assert summarize_agent_output(raw) == "3 dosya düzeltildi."
    assert summarize_agent_output("düz çıktı") == "düz çıktı"
    assert summarize_agent_output("") == "Tamamlandı."


def test_parse_system_decision_and_prompt_lists_attachments():
    d = parse_brain_decision(json.dumps({"kind": "system", "spoken_reply": "Durdurdum.", "system": {"action": "Media_Play_Pause", "arg": ""}}))
    assert d.kind == "system" and d.system_action == "media_play_pause"
    prompt = build_brain_prompt("bak", "", "", [], attachments=[r"C:\a\ekran.png"])
    assert r"- C:\a\ekran.png" in prompt and "focus_start" in prompt
    assert prompt.endswith("bak")


def test_inbox_name_keeps_safe_suffix_only():
    assert inbox_name("rapor.PDF", ".bin").endswith(".pdf")
    assert inbox_name("evil.exe ", ".bin").endswith(".bin")
    assert inbox_name("x.a$b", ".bin").endswith(".bin")
    assert inbox_name("", ".jpg").endswith(".jpg")
    assert "/" not in inbox_name("../../a.txt", ".bin") and "\\" not in inbox_name("..\\a.txt", ".bin")


class _RecordingBrain(BrainProvider):
    def __init__(self, decision):
        super().__init__(KittConfig())
        self.decision = decision
        self.seen = []

    async def decide(self, user_text, vault_context, active_tasks_summary, enabled_agents, history="", attachments=None):
        self.seen.append((user_text, history, attachments, vault_context))
        return self.decision


def _orch(tmp_path, brain, memory=None, on_system_action=None):
    cfg = KittConfig(obsidian_vault_path=str(tmp_path))
    bus = EventBus()
    mgr = AgentManager(cfg, bus, on_notify=lambda m, o: None, sessions_path=tmp_path / "s.json", shim_dir=tmp_path / "sh")
    return bus, KittOrchestrator(
        cfg=cfg,
        bus=bus,
        brain=brain,
        obsidian=ObsidianContextReader(tmp_path),
        agents=mgr,
        approval_gate=ApprovalGate(),
        memory=memory,
        on_system_action=on_system_action,
    )


@pytest.mark.asyncio
async def test_orchestrator_persists_memory_and_seeds_next_session(tmp_path):
    brain = _RecordingBrain(BrainDecision(kind="direct_reply", spoken_reply="Not aldım."))
    _, orch = _orch(tmp_path, brain, memory=ConversationLog(tmp_path))
    await orch.handle_input("render yarın bitsin", origin="desktop", attachments=["C:/x.png"])
    assert brain.seen[0][2] == ["C:/x.png"]
    assert "Uygulama kısayolları:" in brain.seen[0][3]
    _, fresh = _orch(tmp_path, brain, memory=ConversationLog(tmp_path))
    assert "Kullanıcı: render yarın bitsin" in fresh.history_block()


@pytest.mark.asyncio
async def test_orchestrator_runs_system_action_and_reports_failure(tmp_path):
    calls = []

    async def run(action, arg):
        calls.append((action, arg))
        return (action != "lock", "" if action != "lock" else "Kilitlenemedi.")

    brain = _RecordingBrain(BrainDecision(kind="system", spoken_reply="Müzik durdu.", system_action="media_play_pause"))
    bus, orch = _orch(tmp_path, brain, on_system_action=run)
    resp = await orch.handle_input("müziği durdur", origin="desktop")
    assert resp.spoken_text == "Müzik durdu." and calls == [("media_play_pause", "")]
    assert bus.current_state == KittState.IDLE
    brain.decision = BrainDecision(kind="system", spoken_reply="Kilitledim.", system_action="lock")
    resp = await orch.handle_input("kilitle", origin="desktop")
    assert resp.spoken_text == "Kilitlenemedi."
    _, bare = _orch(tmp_path, brain)
    assert "bağlı değil" in (await bare.handle_input("kilitle")).spoken_text
