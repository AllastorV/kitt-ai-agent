from __future__ import annotations

import asyncio
import itertools
import time
from typing import Awaitable, Callable

from kitt.agents.manager import TaskRecord
from kitt.core.i18n import t

JOB_ACTIONS = frozenset({"jobs_list", "job_cancel"})
MAX_KEPT = 12
Progress = Callable[[str], None]
Work = Callable[[Progress], Awaitable[tuple[bool, str]]]


class JobBoard:
    def __init__(self, on_done: Callable[[str], Awaitable[None]] | None = None, clock: Callable[[], float] = time.time) -> None:
        self._on_done = on_done
        self._clock = clock
        self._ids = itertools.count(1)
        self._records: list[TaskRecord] = []
        self._tasks: dict[str, asyncio.Task] = {}
        self.listeners: list[Callable[[], None]] = []

    @property
    def actions(self) -> frozenset[str]:
        return JOB_ACTIONS

    def records(self) -> list[TaskRecord]:
        return list(self._records)

    def running(self) -> list[TaskRecord]:
        return [r for r in self._records if r.status == "running"]

    def _changed(self) -> None:
        for listener in list(self.listeners):
            try:
                listener()
            except Exception:
                pass

    def start(self, title: str, work: Work) -> TaskRecord:
        rec = TaskRecord(task_id=f"is-{next(self._ids)}", agent="K.I.T.T.", project_path="", prompt=title,
                         status="running", origin="desktop", started=self._clock())
        self._records.append(rec)
        finished = [r for r in self._records if r.status != "running"]
        for old in finished[: max(0, len(finished) - MAX_KEPT)]:
            self._records.remove(old)

        def progress(line: str) -> None:
            rec.last_line = line
            self._changed()

        self._tasks[rec.task_id] = asyncio.create_task(self._run(rec, work, progress))
        self._changed()
        return rec

    async def _run(self, rec: TaskRecord, work: Work, progress: Progress) -> None:
        try:
            ok, detail = await work(progress)
        except asyncio.CancelledError:
            ok, detail = False, t("İptal edildi.")
            rec.status = "cancelled"
        except Exception as exc:
            ok, detail = False, t("Hata: {exc}", exc=exc)
        if rec.status == "running":
            rec.status = "done" if ok else "error"
        rec.output = detail
        rec.ended = self._clock()
        self._tasks.pop(rec.task_id, None)
        self._changed()
        if self._on_done is not None:
            line = t("{title} bitti. {detail}", title=rec.prompt, detail=detail) if ok else t("{title} olmadı. {detail}", title=rec.prompt, detail=detail)
            try:
                await self._on_done(line.strip())
            except Exception:
                pass

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "jobs_list":
            live = self.running()
            if not live:
                return True, t("Arka planda çalışan iş yok.")
            return True, "; ".join(f"{r.prompt} ({r.last_line or t('sürüyor')})" for r in live)
        key = arg.strip().lower()
        for rec in self.running():
            if key in (rec.task_id, "") or key in rec.prompt.lower():
                task = self._tasks.get(rec.task_id)
                if task is not None:
                    task.cancel()
                return True, t("{title} işini durduruyorum.", title=rec.prompt)
        return False, t("Böyle çalışan bir iş yok.")

    def describe(self, action: str, arg: str) -> str:
        return ""
