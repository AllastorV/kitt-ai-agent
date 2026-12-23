import asyncio
import time

import pytest
from PyQt6.QtWidgets import QApplication

from kitt.agents.manager import AgentManager
from kitt.app import KittApplication
from kitt.brain.obsidian import ObsidianContextReader
from kitt.brain.providers import BrainDecision, BrainProvider, DispatchSpec
from kitt.config import KittConfig, save_config
from kitt.core.events import EventBus, KittState
from kitt.core.orchestrator import KittOrchestrator
from kitt.core.safety import ApprovalGate, SafetyAction, classify_action, ensure_safety_shims
from kitt.rgb.openrgb_client import OpenRgbController
from kitt.voice.tts import KittTTS


def test_safety_catches_git_flag_push_and_extended_delete_and_no_shim_recursion(tmp_path):
    assert classify_action("git -C repo push origin main").action == SafetyAction.REQUIRE_APPROVAL
    assert classify_action("git --no-pager push").action == SafetyAction.REQUIRE_APPROVAL
    assert classify_action("os.remove('a.txt')").action == SafetyAction.QUARANTINE_DELETE
    assert classify_action("path.unlink()").action == SafetyAction.QUARANTINE_DELETE
    assert classify_action("git clean -fd").action == SafetyAction.QUARANTINE_DELETE

    shim_dir = ensure_safety_shims(tmp_path / "shims")
    git_cmd = (shim_dir / "git.cmd").read_text(encoding="utf-8")
    assert "for %%A in (%*)" in git_cmd
    assert str(shim_dir) not in git_cmd


@pytest.mark.asyncio
async def test_orchestrator_prevalidates_all_tasks_and_skips_wait_when_offline(tmp_path):
    class MultiTaskBrain(BrainProvider):
        def __init__(self, tasks):
            super().__init__(KittConfig())
            self._tasks = tasks

        async def decide(self, user_text, vault_context, active_tasks_summary, enabled_agents, history="", attachments=None):
            return BrainDecision(kind="dispatch", spoken_reply="Başlatıyorum.", tasks=self._tasks)

    cfg = KittConfig(obsidian_vault_path=str(tmp_path), watchdog_seconds=10.0)
    bus = EventBus()
    ran = []
    mgr = AgentManager(
        cfg,
        bus,
        on_notify=lambda m, o: None,
        sessions_path=tmp_path / "sessions.json",
        shim_dir=tmp_path / "shims",
    )

    async def rec_runner(prompt, cwd, session_id, on_chunk):
        ran.append(prompt)
        return ("ok", "s1")

    mgr.register_runner("antigravity", rec_runner)
    orch = KittOrchestrator(
        cfg=cfg,
        bus=bus,
        brain=MultiTaskBrain(
            [
                DispatchSpec(agent="antigravity", project_path=str(tmp_path), prompt="pytest"),
                DispatchSpec(agent="antigravity", project_path=str(tmp_path), prompt="rm -rf dist"),
            ]
        ),
        obsidian=ObsidianContextReader(tmp_path),
        agents=mgr,
        approval_gate=ApprovalGate(),
    )
    resp = await orch.handle_input("test ve sil", origin="telegram")
    await asyncio.sleep(0.05)
    assert "_silinecekler" in resp.spoken_text
    assert ran == []

    orch_offline = KittOrchestrator(
        cfg=cfg,
        bus=bus,
        brain=MultiTaskBrain(
            [DispatchSpec(agent="antigravity", project_path=str(tmp_path), prompt="git push origin main")]
        ),
        obsidian=ObsidianContextReader(tmp_path),
        agents=mgr,
        approval_gate=ApprovalGate(),
        on_approval_request=lambda rid, s: None,
        has_approval_channel=lambda: False,
    )
    t0 = time.monotonic()
    resp_off = await orch_offline.handle_input("pushla", origin="desktop")
    assert (time.monotonic() - t0) < 1.0
    assert "onay" in resp_off.spoken_text.lower()


@pytest.mark.asyncio
async def test_queued_task_cancel_cleans_status_and_bg_tasks(tmp_path):
    cfg = KittConfig(max_concurrent_agents=1, watchdog_seconds=10.0)
    mgr = AgentManager(
        cfg,
        EventBus(),
        on_notify=lambda m, o: None,
        sessions_path=tmp_path / "sessions.json",
        shim_dir=tmp_path / "shims",
    )

    async def slow(prompt, cwd, session_id, on_chunk):
        await asyncio.sleep(2.0)
        return ("ok", "")

    mgr.register_runner("antigravity", slow)
    r1 = await mgr.submit("antigravity", str(tmp_path), "first", origin="telegram")
    r2 = await mgr.submit("antigravity", str(tmp_path), "second", origin="telegram")
    await asyncio.sleep(0.03)
    assert await mgr.cancel(r2.task_id) is True
    await asyncio.sleep(0.05)
    assert mgr.get_task(r2.task_id).status == "cancelled"
    assert r2.task_id not in mgr._bg_tasks
    await mgr.cancel(r1.task_id)


def test_tts_lock_prevents_janitor_release_during_active_synthesis():
    tts = KittTTS(KittConfig(), EventBus())
    tts._model = object()
    tts._last_used = time.monotonic() - 999.0
    with tts._lock:
        assert tts.release_vram_if_idle(idle_seconds=300.0) is False
        assert tts._model is not None
    assert tts.release_vram_if_idle(idle_seconds=300.0) is True
    assert tts._model is None


def test_settings_live_reload_propagates_to_all_subsystems(tmp_path):
    qt = QApplication.instance() or QApplication([])
    cfg_path = tmp_path / "config.json"
    save_config(KittConfig(allowed_user_id=111, manager_brain="antigravity", openrgb_enabled=False), cfg_path)
    app = KittApplication(config_path=cfg_path, register_hotkey=False)
    updated = KittConfig(
        allowed_user_id=222,
        manager_brain="claude",
        enabled_agents={"antigravity": False, "claude": True, "codex": True},
        max_concurrent_agents=3,
        obsidian_vault_path=str(tmp_path / "new_vault"),
        openrgb_enabled=False,
        voice_fx_enabled=False,
    )
    app._on_settings_saved(updated)
    assert app.telegram.is_authorized(111) is False
    assert app.telegram.is_authorized(222) is True
    assert app.agents.enabled_agent_names() == ["claude", "codex"]
    assert app.tts._cfg.voice_fx_enabled is False
    assert app.brain.__class__.__name__ == "ClaudeBrain"
    app.shutdown()
    assert qt is not None


def test_openrgb_drop_client_disconnects_and_event_bus_isolates_bad_listener():
    bus = EventBus()
    good_seen = []

    def broken(_s, _d):
        raise RuntimeError("deleted widget")

    bus.subscribe_state(broken)
    bus.subscribe_state(lambda s, d: good_seen.append(s))
    bus.set_state(KittState.WORKING, "x")
    assert good_seen == [KittState.WORKING]

    class FailingDev:
        def __init__(self):
            self.colors = [type("C", (), {"red": 1, "green": 2, "blue": 3})()]

        def set_color(self, _c):
            raise OSError("lost")

        def set_colors(self, _c):
            raise OSError("lost")

    class TrackClient:
        def __init__(self):
            self.devices = [FailingDev()]
            self.disconnected = False

        def disconnect(self):
            self.disconnected = True

    ctrl = OpenRgbController(KittConfig(), EventBus())
    cli = TrackClient()
    ctrl.attach_client(cli)
    ctrl.on_state_changed(KittState.WORKING)
    assert cli.disconnected is True
    assert ctrl.is_connected is False
