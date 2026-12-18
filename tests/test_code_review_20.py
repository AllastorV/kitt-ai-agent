import asyncio
import os
import queue
import sys
import time
from collections import OrderedDict
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QWidget

from kitt.agents.base import resolve_work_dir, stop_process
from kitt.agents.manager import MAX_RECORDS, AgentManager, TaskRecord
from kitt.brain.obsidian import ObsidianContextReader
from kitt.config import KittConfig
from kitt.core.calendar_actions import confirm_word
from kitt.core.events import EventBus, KittState
from kitt.core.safety import ensure_safety_shims, shell_command_deletes
from kitt.core.screen import prune_inbox
from kitt.rgb.openrgb_client import OpenRgbController
from kitt.ui import hud_tools
from kitt.ui.hud_more import TimerView
from kitt.ui.hud_tools import MapView, git_action
from kitt.voice.stt import WhisperServer

_APP = None


def _qapp() -> QApplication:
    global _APP
    _APP = QApplication.instance() or QApplication([])
    return _APP


def _wait(cond, timeout=3.0) -> bool:
    app = _qapp()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_map_is_live_only_with_markers_and_caches_are_bounded(monkeypatch) -> None:
    _qapp()
    host = QWidget()
    view = MapView(host)
    view._queue = queue.Queue()
    assert view.live is False
    view.markers.append((28.9, 41.0, "x"))
    assert view.live is True
    cache: OrderedDict = OrderedDict()
    monkeypatch.setattr(hud_tools, "TILE_CACHE", 3)
    for i in range(5):
        MapView._remember(cache, i, i)
    assert list(cache) == [2, 3, 4]


def test_failed_tile_waits_before_retry() -> None:
    _qapp()
    host = QWidget()
    view = MapView(host)
    view._queue = queue.Queue()
    view._failed[(3, 1, 1)] = time.monotonic()
    assert view._tile(3, 1, 1) is None
    assert view._queue.empty()
    view._failed[(3, 1, 1)] = time.monotonic() - hud_tools.TILE_RETRY_S - 1
    view._tile(3, 1, 1)
    assert view._queue.get_nowait() == (3, 1, 1)


def test_timer_fires_without_paint() -> None:
    _qapp()
    host = QWidget()
    view = TimerView(host)
    fired: list[str] = []
    view.on_done = fired.append
    view.start("1 sn çay")
    assert _wait(lambda: fired == ["çay"], 4.0)
    view.start("5 dk")
    view.stop()
    assert not view._alarm.isActive()


def test_git_action_reports_missing_git(monkeypatch, tmp_path: Path) -> None:
    def boom(*_a, **_k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(hud_tools.subprocess, "run", boom)
    ok, msg = git_action(str(tmp_path), "undo")
    assert ok is False and msg


def test_work_dir_refuses_missing_path_and_uses_workspace(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        resolve_work_dir(str(tmp_path / "yok"))
    ws = tmp_path / "ws"
    assert resolve_work_dir("", workspace=ws) == str(ws)
    assert ws.is_dir()
    assert resolve_work_dir(str(tmp_path)) == str(tmp_path)


def _vault(tmp_path: Path) -> ObsidianContextReader:
    (tmp_path / "work" / "active").mkdir(parents=True)
    (tmp_path / "work" / "active" / "Projeler.md").write_text(
        "| Proje | Durum | Yol | Not |\n"
        "|---|---|---|---|\n"
        "| **FIXER (Resolve)** | Aktif | `C:\\fixer` | a |\n"
        "| **TEMPORAL (Resolve)** | Aktif | `C:\\temporal` | b |\n",
        encoding="utf-8",
    )
    return ObsidianContextReader(tmp_path)


def test_project_match_is_strict(tmp_path: Path) -> None:
    reader = _vault(tmp_path)
    assert reader.resolve_project("fixer testlerini koştur").name.startswith("FIXER")
    assert reader.resolve_project("resolve'da bir şey dene") is None
    assert reader.resolve_project("fix et şunu") is None


@pytest.mark.skipif(sys.platform == "win32", reason="posix process group")
def test_stop_process_kills_child_tree() -> None:
    async def flow() -> int:
        proc = await asyncio.create_subprocess_exec(
            "sh", "-c", "sleep 60 & echo $!; wait", stdout=asyncio.subprocess.PIPE, start_new_session=True
        )
        child = int((await proc.stdout.readline()).decode().strip())
        await stop_process(proc, grace=1.0)
        return child

    child = asyncio.run(flow())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail("child survived")


def test_delete_shims_and_shell_guard(tmp_path: Path) -> None:
    shims = ensure_safety_shims(tmp_path)
    for name in ("rm", "del", "erase", "rd", "rmdir"):
        assert (shims / f"{name}.cmd").exists()
    assert shell_command_deletes(["-Command", "Remove-Item -Recurse C:\\x"])
    assert shell_command_deletes(["-c", "del /q a.txt"])
    assert shell_command_deletes(["-Command", "Get-Item x; ri y"])
    assert not shell_command_deletes(["-Command", "Get-ChildItem -Recurse | Select-Object Name"])
    scope: dict = {}
    exec((shims / "kitt_guard.py").read_text(encoding="utf-8"), scope)
    assert scope["blocked"](["rmdir", "/s", "x"]) and not scope["blocked"](["dir"])


def test_push_permission_only_for_gated_specs(tmp_path: Path) -> None:
    from kitt.brain.providers import BrainDecision, BrainProvider, DispatchSpec
    from kitt.core.orchestrator import KittOrchestrator
    from kitt.core.safety import ApprovalGate

    class Brain(BrainProvider):
        async def decide(self, *_a, **_k):
            return BrainDecision(
                kind="dispatch",
                spoken_reply="tamam",
                tasks=[
                    DispatchSpec(agent="claude", project_path=str(tmp_path), prompt="git push origin main"),
                    DispatchSpec(agent="codex", project_path=str(tmp_path), prompt="testleri koş"),
                ],
            )

    class Agents:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool]] = []

        def list_tasks(self):
            return []

        def enabled_agent_names(self):
            return ["claude", "codex"]

        async def submit(self, agent, path, prompt, origin="", allow_push=False):
            self.calls.append((prompt, allow_push))
            return TaskRecord(task_id=str(len(self.calls)), agent=agent or "", project_path=path, prompt=prompt)

    async def flow(agents: "Agents") -> None:
        cfg = KittConfig(obsidian_vault_path=str(tmp_path))
        gate = ApprovalGate()
        orch = KittOrchestrator(
            cfg=cfg,
            bus=EventBus(),
            brain=Brain(cfg),
            obsidian=ObsidianContextReader(tmp_path),
            agents=agents,
            approval_gate=gate,
            on_approval_request=lambda rid, _s: asyncio.get_running_loop().call_later(0.01, gate.resolve, rid, True),
        )
        await orch.handle_input("pushla ve test et", origin="telegram")

    agents = Agents()
    asyncio.run(flow(agents))
    assert dict(agents.calls) == {"git push origin main": True, "testleri koş": False}


def test_confirm_word_is_strict() -> None:
    assert confirm_word("evet") == "yes"
    assert confirm_word("onayla") == "yes"
    for word in ("tamam", "olur", "ok", "sure", "ekle", "kaydet"):
        assert confirm_word(word) == ""


class _Dev:
    name = "Fan"

    def __init__(self) -> None:
        self.writes = 0
        self.colors = []

    def set_color(self, _c, fast=False) -> None:
        time.sleep(0.05)
        self.writes += 1


class _Client:
    def __init__(self) -> None:
        self.devices = [_Dev()]

    def disconnect(self) -> None:
        pass


def test_threaded_rgb_does_not_block_callers() -> None:
    ctrl = OpenRgbController(KittConfig(openrgb_enabled=True), EventBus(), threaded=True)
    client = _Client()
    ctrl.attach_client(client)
    ctrl.on_state_changed(KittState.SPEAKING)
    start = time.monotonic()
    for i in range(20):
        ctrl._last_amp_push = 0.0
        ctrl.on_amplitude(i / 20)
    assert time.monotonic() - start < 0.2
    ctrl.flush(2.0)
    assert 1 <= client.devices[0].writes < 20
    ctrl.close()


def test_whisper_server_retries_after_backoff(monkeypatch, tmp_path: Path) -> None:
    server = WhisperServer(tmp_path / "missing-server", tmp_path / "m.bin")
    assert server.ensure() is False
    assert server.failed
    server._retry_at = time.monotonic() - 1
    assert not server.failed
    server.reset()
    assert not server.failed


def test_manager_prunes_finished_records(tmp_path: Path) -> None:
    mgr = AgentManager(KittConfig(), EventBus(), on_notify=lambda m, o: None, sessions_path=tmp_path / "s.json", shim_dir=tmp_path / "sh")
    for i in range(MAX_RECORDS + 30):
        mgr._records[f"t{i}"] = TaskRecord(task_id=f"t{i}", agent="claude", project_path="", prompt="", status="done")
    mgr._records["run"] = TaskRecord(task_id="run", agent="claude", project_path="", prompt="", status="running")
    mgr._prune_records()
    assert len(mgr._records) == MAX_RECORDS
    assert "run" in mgr._records and "t0" not in mgr._records


def test_inbox_prune_removes_old_files(tmp_path: Path) -> None:
    old = tmp_path / "old.png"
    new = tmp_path / "new.png"
    old.write_text("x")
    new.write_text("x")
    past = time.time() - 30 * 86400
    os.utime(old, (past, past))
    assert prune_inbox(tmp_path) == 1
    assert not old.exists() and new.exists()


def test_hud_hide_with_unknown_kind_hides_nothing() -> None:
    from kitt.ui.hud import HudManager

    _qapp()
    hud = HudManager(EventBus(), lambda: [])
    hud._handle("show", "result")
    hud._handle("show", "system")
    panels = dict(hud.panels)
    hud._handle("hide", "bilinmeyen")
    assert all(p._closing is None for p in panels.values())
    hud._handle("hide", "")
    assert all(p._closing is not None or not p.isVisible() for p in panels.values())
    hud.close()
