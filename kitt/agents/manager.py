from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from kitt.agents.antigravity import AntigravityAdapter
from kitt.agents.base import AgentAdapter
from kitt.agents.claude import ClaudeAdapter
from kitt.agents.codex import CodexAdapter
from kitt.config import KittConfig
from kitt.core.events import EventBus, KittState
from kitt.core.naming import fill
from kitt.core.i18n import t

RunnerCallable = Callable[[str, str, str, Callable[[str], None]], Awaitable[tuple[str, str]]]


@dataclass
class TaskRecord:
    task_id: str
    agent: str
    project_path: str
    prompt: str
    status: str = "queued"
    output: str = ""
    session_id: str = ""
    origin: str = "telegram"
    started: float = 0.0
    ended: float = 0.0
    last_line: str = ""
    live: str = ""


MAX_RECORDS = 200
_AGENT_NAMES = {"antigravity": "Antigravity", "claude": "Claude", "codex": "Codex"}


def summarize_agent_output(output: str, limit: int = 400) -> str:
    for line in reversed(output.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        result = data.get("result") if isinstance(data, dict) else None
        if isinstance(result, str) and result.strip():
            return result.strip()[:limit]
    return output.strip()[-limit:] if output.strip() else t("Tamamlandı.")


def _default_sessions_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "KITT" / "sessions.json"
    return Path.home() / ".kitt" / "sessions.json"


class AgentManager:
    def __init__(
        self,
        cfg: KittConfig,
        bus: EventBus,
        on_notify: Callable[[str, str], None],
        sessions_path: Path | None = None,
        shim_dir: Path | None = None,
        on_spoken: Callable[[str, bool, str], None] | None = None,
    ) -> None:
        self._cfg = cfg
        self._bus = bus
        self._on_notify = on_notify
        self._on_spoken = on_spoken or (lambda _text, _ok, _origin="desktop": None)
        self._sessions_path = sessions_path or _default_sessions_path()
        self._semaphore = asyncio.Semaphore(max(1, int(cfg.max_concurrent_agents)))
        self._project_locks: dict[str, asyncio.Lock] = {}
        self._records: dict[str, TaskRecord] = {}
        self._bg_tasks: dict[str, asyncio.Task[None]] = {}
        self._adapters: dict[str, AgentAdapter] = {
            "antigravity": AntigravityAdapter(cfg, shim_dir=shim_dir),
            "claude": ClaudeAdapter(cfg, shim_dir=shim_dir),
            "codex": CodexAdapter(cfg, shim_dir=shim_dir),
        }
        self._custom_runners: dict[str, RunnerCallable] = {}

    def register_runner(self, agent: str, runner: RunnerCallable) -> None:
        self._custom_runners[agent.lower()] = runner

    def update_config(self, cfg: KittConfig) -> None:
        old_cap = int(self._cfg.max_concurrent_agents)
        self._cfg = cfg
        for adapter in self._adapters.values():
            adapter.update_config(cfg)
        if int(cfg.max_concurrent_agents) != old_cap:
            self._semaphore = asyncio.Semaphore(max(1, int(cfg.max_concurrent_agents)))

    def enabled_agent_names(self) -> list[str]:
        return [
            name
            for name in self._cfg.agent_priority
            if self._cfg.enabled_agents.get(name, False)
        ]

    def _resolve_agent(self, requested: str | None) -> str:
        if requested:
            key = requested.strip().lower()
            if not self._cfg.enabled_agents.get(key, False):
                raise ValueError(t("Ajan ayarlardan kapalı: {key}", key=key))
            return key
        enabled = self.enabled_agent_names()
        if not enabled:
            raise ValueError(t("Hiçbir ajan etkin değil."))
        return enabled[0]

    def _load_sessions(self) -> dict[str, dict[str, str]]:
        if not self._sessions_path.exists():
            return {}
        try:
            return json.loads(self._sessions_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    def _save_session(self, project_path: str, agent: str, session_id: str, output: str) -> None:
        data = self._load_sessions()
        key = f"{project_path.lower()}::{agent}"
        tail = output.strip()[-600:]
        data[key] = {"session_id": session_id, "summary": tail}
        self._sessions_path.parent.mkdir(parents=True, exist_ok=True)
        self._sessions_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def _get_session(self, project_path: str, agent: str) -> tuple[str, str]:
        data = self._load_sessions()
        entry = data.get(f"{project_path.lower()}::{agent}", {})
        return str(entry.get("session_id", "")), str(entry.get("summary", ""))

    def _project_lock(self, project_path: str) -> asyncio.Lock:
        key = (project_path or "_global").strip().lower()
        lock = self._project_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._project_locks[key] = lock
        return lock

    async def submit(
        self,
        agent: str | None,
        project_path: str,
        prompt: str,
        origin: str = "telegram",
        allow_push: bool = False,
    ) -> TaskRecord:
        selected = self._resolve_agent(agent)
        task_id = uuid.uuid4().hex[:8]
        rec = TaskRecord(
            task_id=task_id,
            agent=selected,
            project_path=project_path,
            prompt=prompt,
            status="queued",
            origin=origin,
        )
        self._records[task_id] = rec
        self._prune_records()
        bg = asyncio.create_task(self._execute(rec, allow_push=allow_push))
        self._bg_tasks[task_id] = bg
        return rec

    def _prune_records(self) -> None:
        extra = len(self._records) - MAX_RECORDS
        if extra <= 0:
            return
        for task_id in [k for k, r in self._records.items() if r.status not in ("queued", "running")][:extra]:
            self._records.pop(task_id, None)

    async def _execute(self, rec: TaskRecord, allow_push: bool = False) -> None:
        proj_lock = self._project_lock(rec.project_path)
        stop_watch = asyncio.Event()
        watcher: asyncio.Task[None] | None = None
        try:
            async with proj_lock:
                async with self._semaphore:
                    rec.status = "running"
                    rec.started = time.monotonic()
                    self._bus.set_state(KittState.WORKING, f"{rec.agent}:{rec.task_id}")
                    last_activity = [time.monotonic()]

                    def _on_chunk(_text: str) -> None:
                        last_activity[0] = time.monotonic()
                        rec.live = (rec.live + _text if _text.endswith("\n") else rec.live + _text + "\n")[-40000:]
                        lines = [ln.strip() for ln in _text.splitlines() if ln.strip()]
                        if lines:
                            rec.last_line = lines[-1][:160]

                    async def _watchdog() -> None:
                        interval = max(0.02, float(self._cfg.watchdog_seconds))
                        while not stop_watch.is_set():
                            remaining = max(0.02, interval - (time.monotonic() - last_activity[0]))
                            try:
                                await asyncio.wait_for(stop_watch.wait(), timeout=remaining)
                                return
                            except asyncio.TimeoutError:
                                if time.monotonic() - last_activity[0] >= interval:
                                    self._on_notify(
                                        t("Görev {task} ({agent}) süredir sessiz, arka planda çalışmaya devam ediyor.", task=rec.task_id, agent=rec.agent),
                                        rec.origin,
                                    )
                                    last_activity[0] = time.monotonic()

                    watcher = asyncio.create_task(_watchdog())
                    prev_session, prev_summary = self._get_session(rec.project_path, rec.agent)
                    custom = self._custom_runners.get(rec.agent)
                    if custom is not None:
                        output, new_sid = await custom(rec.prompt, rec.project_path, prev_session, _on_chunk)
                    else:
                        adapter = self._adapters[rec.agent]
                        output, new_sid = await adapter.run(
                            rec.prompt,
                            rec.project_path,
                            prev_session,
                            _on_chunk,
                            rolling_context=prev_summary,
                            allow_push=allow_push,
                        )
                    rec.output = output
                    rec.session_id = new_sid
                    rec.status = "done"
                    self._save_session(rec.project_path, rec.agent, new_sid, output)
                    summary = summarize_agent_output(output)
                    self._on_notify(t("Görev {task} ({agent}) bitti: {summary}", task=rec.task_id, agent=rec.agent, summary=summary), rec.origin)
                    self._on_spoken(fill(t("@ad, {agent} görevi bitti.", agent=_AGENT_NAMES.get(rec.agent, rec.agent))), True, rec.origin)
        except asyncio.CancelledError:
            rec.status = "cancelled"
            self._on_notify(t("Görev {task} ({agent}) iptal edildi.", task=rec.task_id, agent=rec.agent), rec.origin)
        except Exception as exc:
            rec.status = "error"
            rec.output = str(exc)
            self._bus.set_state(KittState.ERROR, str(exc))
            self._on_notify(t("Görev {task} ({agent}) hata aldı: {exc}", task=rec.task_id, agent=rec.agent, exc=exc), rec.origin)
            self._on_spoken(fill(t("@ad, {agent} görevi hata aldı.", agent=_AGENT_NAMES.get(rec.agent, rec.agent))), False, rec.origin)
        finally:
            rec.ended = time.monotonic()
            stop_watch.set()
            if watcher is not None:
                watcher.cancel()
                try:
                    await watcher
                except asyncio.CancelledError:
                    pass
            self._bg_tasks.pop(rec.task_id, None)
            if rec.status != "error" and not any(r.status == "running" for r in self._records.values()):
                self._bus.set_state(KittState.IDLE, "")

    async def cancel_all(self) -> None:
        tasks = list(self._bg_tasks.values())
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def cancel(self, task_id: str) -> bool:
        bg = self._bg_tasks.get(task_id)
        if not bg or bg.done():
            return False
        bg.cancel()
        return True

    def get_task(self, task_id: str) -> TaskRecord | None:
        return self._records.get(task_id)

    def list_tasks(self) -> list[TaskRecord]:
        return list(self._records.values())
