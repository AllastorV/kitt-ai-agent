import asyncio

import pytest

from kitt.agents.antigravity import AntigravityAdapter
from kitt.agents.claude import ClaudeAdapter
from kitt.agents.codex import CodexAdapter
from kitt.agents.manager import AgentManager
from kitt.config import KittConfig
from kitt.core.events import EventBus


def test_agent_adapters_build_commands_with_guardrail_and_shims(tmp_path):
    cfg = KittConfig()
    agy = AntigravityAdapter(cfg, shim_dir=tmp_path)
    cmd_agy = agy.build_command("testleri koştur", session_id="")
    assert cfg.agy_path in cmd_agy and "--model" in cmd_agy
    assert "_silinecekler" in " ".join(cmd_agy)

    cld = ClaudeAdapter(cfg, shim_dir=tmp_path)
    cmd_cld = cld.build_command("devam et", session_id="sess-42")
    assert "--resume" in cmd_cld and "sess-42" in cmd_cld

    cdx = CodexAdapter(cfg, shim_dir=tmp_path)
    cmd_cdx = cdx.build_command("kontrol et", session_id="")
    assert cfg.codex_path in cmd_cdx and "exec" in cmd_cdx

    env = agy.build_env()
    assert env["PATH"].startswith(str(tmp_path))


@pytest.mark.asyncio
async def test_agent_manager_disabled_priority_watchdog_and_project_lock(tmp_path):
    alerts = []
    cfg = KittConfig(
        enabled_agents={"antigravity": True, "claude": False, "codex": False},
        agent_priority=["claude", "antigravity", "codex"],
        max_concurrent_agents=2,
        watchdog_seconds=0.06,
    )
    bus = EventBus()
    mgr = AgentManager(
        cfg,
        bus,
        on_notify=lambda msg, origin: alerts.append((msg, origin)),
        sessions_path=tmp_path / "sessions.json",
        shim_dir=tmp_path / "shims",
    )

    with pytest.raises(ValueError):
        await mgr.submit("claude", str(tmp_path), "run tests", origin="telegram")

    order = []

    async def slow_runner(prompt, cwd, session_id, on_chunk):
        order.append(("start", prompt))
        await asyncio.sleep(0.15)
        order.append(("end", prompt))
        return (f"done:{prompt}", "sess-99")

    mgr.register_runner("antigravity", slow_runner)
    r1 = await mgr.submit(None, str(tmp_path), "job1", origin="telegram")
    r2 = await mgr.submit(None, str(tmp_path), "job2", origin="telegram")
    assert r1.agent == "antigravity"
    await asyncio.sleep(0.38)

    assert order == [("start", "job1"), ("end", "job1"), ("start", "job2"), ("end", "job2")]
    assert any("sessiz" in m.lower() for m, _ in alerts)
    assert any("done:job1" in m for m, _ in alerts)
    assert mgr.get_task(r1.task_id).status == "done"
    assert mgr.get_task(r1.task_id).session_id == "sess-99"


@pytest.mark.asyncio
async def test_agent_manager_cancel_releases_slot(tmp_path):
    cfg = KittConfig(max_concurrent_agents=1, watchdog_seconds=10.0)
    mgr = AgentManager(
        cfg,
        EventBus(),
        on_notify=lambda m, o: None,
        sessions_path=tmp_path / "sessions.json",
        shim_dir=tmp_path / "shims",
    )

    async def hang_runner(prompt, cwd, session_id, on_chunk):
        await asyncio.sleep(5.0)
        return ("never", "")

    mgr.register_runner("antigravity", hang_runner)
    rec = await mgr.submit("antigravity", str(tmp_path), "hang", origin="desktop")
    await asyncio.sleep(0.03)
    assert await mgr.cancel(rec.task_id) is True
    await asyncio.sleep(0.03)
    assert mgr.get_task(rec.task_id).status == "cancelled"
