from __future__ import annotations

import asyncio
import inspect
import logging
import re
import uuid
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Awaitable, Callable

from kitt.agents.manager import AgentManager
from kitt.brain.obsidian import ObsidianContextReader
from kitt.brain.providers import BrainProvider
from kitt.config import KittConfig
from kitt.core.active_window import ActiveWindow, deictic_steps
from kitt.core.task_inbox import TaskInbox
from kitt.core.events import EventBus, KittState
from kitt.core.memory import ConversationLog
from kitt.core.safety import ApprovalGate, SafetyAction, classify_action, quarantine_name
from kitt.core.naming import speaker_label
from kitt.core.rules import redact
from kitt.core.i18n import t

_LOG = logging.getLogger("kitt.orchestrator")


def _takes(fn: Callable[..., object] | None, name: str) -> bool:
    if fn is None:
        return False
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
DATA_ACTIONS = frozenset({"weather_show", "panel_show"})
CONTEXT_TIMEOUT_S = 2.0
PANEL_WAIT_S = 2.5
_TURN_FACTS: ContextVar[list[str] | None] = ContextVar("kitt_turn_facts", default=None)
SystemActionFn = Callable[[str, str], Awaitable[tuple[bool, str]]]
_KARR_RE = re.compile(r"\bkarr")
_KITT_RE = re.compile(r"\bkitt")
SELF_MOD_RE = re.compile(
    r"(modify|reprogram|rewrite|upgrade|hack|mod)\s+(yourself|your\s+(own\s+)?(code|settings|config|programming))"
    r"|change\s+your\s+(own\s+)?(settings|config|code|programming)"
    r"|kendini\s+(modla|modifiye|değiştir|degistir|güncelle|guncelle|programla|yeniden\s+(yaz|programla)|hackle)"
    r"|kendi\s+(ayar|kod|program)\w*\s+(değiştir|degistir|düzenle|duzenle|güncelle|guncelle|modla)"
    r"|(ayarlarını|ayarlarini|kodunu)\s+(değiştir|degistir|düzenle|duzenle|modla)"
)


@dataclass(frozen=True)
class OrchestratorResponse:
    spoken_text: str
    code_or_log: str = ""
    origin: str = "telegram"


class KittOrchestrator:
    def __init__(
        self,
        cfg: KittConfig,
        bus: EventBus,
        brain: BrainProvider,
        obsidian: ObsidianContextReader,
        agents: AgentManager,
        approval_gate: ApprovalGate,
        on_approval_request: Callable[[str, str], None] | None = None,
        has_approval_channel: Callable[[], bool] | None = None,
        history_turns: int = 8,
        memory: ConversationLog | None = None,
        on_system_action: SystemActionFn | None = None,
        context_provider: Callable[[], Awaitable[str]] | None = None,
        confirm_handler: Callable[[str], Awaitable[str | None]] | None = None,
        panel_hints: Callable[[str], list[tuple[str, str]]] | None = None,
        on_steps: Callable[[list[tuple[str, str]]], Awaitable[tuple[bool, str]]] | None = None,
        search_provider: Callable[[str], str] | None = None,
        active_window: ActiveWindow | None = None,
        quick_handler: Callable[[str], Awaitable[tuple[bool, str] | None]] | None = None,
        task_inbox: TaskInbox | None = None,
    ) -> None:
        self._cfg = cfg
        self._bus = bus
        self._brain = brain
        self._obsidian = obsidian
        self._agents = agents
        self._approval_gate = approval_gate
        self._on_approval_request = on_approval_request
        self._has_approval_channel = has_approval_channel
        self._history: deque[tuple[str, str]] = deque(maxlen=history_turns)
        self._context_files: list[str] = []
        self._memory = memory
        self._on_system_action = on_system_action
        self._late_panels: set[asyncio.Future] = set()
        self._context_provider = context_provider
        self._confirm_handler = confirm_handler
        self._confirm_spoken = _takes(confirm_handler, "spoken")
        self._quick_handler = quick_handler
        self._inbox = task_inbox
        self._panel_hints = panel_hints
        self._on_steps = on_steps
        self._search_provider = search_provider
        self._active = active_window
        self._persona = "kitt"
        if memory is not None:
            try:
                self._history.extend(memory.recent_turns(history_turns))
            except OSError as exc:
                _LOG.warning("memory_load_failed err=%s", exc)

    def update_config(self, cfg: KittConfig, brain: BrainProvider) -> None:
        self._cfg = cfg
        self._brain = brain
        self._brain.persona = self._persona
        turns = max(1, int(getattr(cfg, "brain_history_turns", self._history.maxlen or 8)))
        if turns != self._history.maxlen:
            self._history = deque(self._history, maxlen=turns)

    @property
    def _facts(self) -> list[str]:
        return _TURN_FACTS.get() or []

    @property
    def persona(self) -> str:
        return self._persona

    def set_persona(self, persona: str) -> None:
        self._persona = "karr" if persona == "karr" else "kitt"
        self._brain.persona = self._persona
        self._bus.set_mode("karr", 1.0 if self._persona == "karr" else 0.0)

    def _switch_persona_for(self, text: str) -> None:
        lowered = text.lower()
        if self._persona == "kitt" and (_KARR_RE.search(lowered) or SELF_MOD_RE.search(lowered)):
            self.set_persona("karr")
        elif self._persona == "karr" and _KITT_RE.search(lowered) and not _KARR_RE.search(lowered):
            self.set_persona("kitt")

    def _hinted_panels(self, text: str, decision) -> list[tuple[str, str]]:
        panels = list(decision.panels)
        if self._panel_hints is None or decision.kind == "dispatch":
            return panels
        try:
            hints = self._panel_hints(text)
        except Exception as exc:
            _LOG.warning("panel_hints_failed err=%s", exc)
            return panels
        used = {a.split("_")[0] for a, _ in panels}
        if decision.kind == "system" and decision.system_action:
            used.add(decision.system_action.split("_")[0])
        for action, arg in hints:
            if action.split("_")[0] not in used:
                panels.append((action, arg))
                used.add(action.split("_")[0])
        return panels[:3]

    async def _open_panel(self, action: str, arg: str) -> str:
        try:
            ok, detail = await self._on_system_action(action, arg)
        except Exception as exc:
            _LOG.warning("panel_action_failed action=%s err=%s", action, exc)
            return ""
        return detail if ok and detail and action in DATA_ACTIONS else ""

    async def _open_panels(self, panels: list[tuple[str, str]]) -> None:
        facts: list[str] = []
        _TURN_FACTS.set(facts)
        if self._on_system_action is None or not panels:
            return
        tasks = [asyncio.ensure_future(self._open_panel(action, arg)) for action, arg in panels]
        done, pending = await asyncio.wait(tasks, timeout=PANEL_WAIT_S)
        for task in pending:
            self._late_panels.add(task)
            task.add_done_callback(self._late_panels.discard)
        facts.extend(task.result() for task in tasks if task in done and task.result())

    def _active_summary(self) -> str:
        tasks = self._agents.list_tasks()
        if not tasks:
            return t("Aktif görev yok.")
        return "\n".join(
            f"- {t.task_id} [{t.agent}] {t.status} ({t.project_path})" for t in tasks[-8:]
        )

    def history_block(self) -> str:
        return "\n".join(f"{speaker_label()}: {user}\nK.I.T.T.: {reply}" for user, reply in self._history)

    def clear_history(self) -> None:
        self._history.clear()
        self._context_files.clear()
        reset = getattr(self._brain, "reset", None)
        if callable(reset):
            reset()

    def attach_files(self, paths: list[str]) -> list[str]:
        added: list[str] = []
        for raw in paths:
            cleaned = str(raw).strip()
            if not cleaned:
                continue
            resolved = str(Path(cleaned).resolve()) if Path(cleaned).exists() else cleaned
            if resolved not in self._context_files:
                self._context_files.append(resolved)
                added.append(resolved)
        if len(self._context_files) > 12:
            self._context_files = self._context_files[-12:]
        return added

    def context_files(self) -> list[str]:
        return list(self._context_files)

    def clear_context_files(self) -> None:
        self._context_files.clear()

    def wake(self, detail: str = "") -> None:
        self._bus.wake(detail)

    async def handle_input(
        self,
        text: str,
        origin: str = "telegram",
        attachments: list[str] | None = None,
        on_speech: Callable[[str], None] | None = None,
        spoken: bool | None = None,
    ) -> OrchestratorResponse:
        if spoken is None:
            spoken = origin == "desktop"
        cleaned = text.strip()
        if not cleaned:
            return OrchestratorResponse(spoken_text="", origin=origin)
        self._bus.wake(origin)
        handled = None
        if self._confirm_handler is not None:
            try:
                if self._confirm_spoken:
                    handled = await self._confirm_handler(cleaned, spoken=spoken)
                else:
                    handled = await self._confirm_handler(cleaned)
            except Exception as exc:
                _LOG.warning("confirm_handler_failed err=%s", exc)
        if not handled and self._inbox is not None and not attachments:
            handled = {
                "stop": t("Durduruyorum."),
                "added": t("Plana ekledim, sıradaki adımda dikkate alırım."),
                "full": t("Şu an yeterince ek talimat var, görev bitince söyle."),
            }.get(self._inbox.offer(cleaned), "")
        if handled:
            resp = OrchestratorResponse(spoken_text=handled, origin=origin)
        else:
            self._switch_persona_for(cleaned)
            _TURN_FACTS.set([])
            resp = await self._handle_turn(cleaned, origin, attachments or [], on_speech)
            facts = [f for f in self._facts if f not in resp.spoken_text]
            if facts:
                resp = replace(resp, spoken_text=" ".join([resp.spoken_text, *facts]).strip())
        resp = replace(resp, spoken_text=redact(resp.spoken_text), code_or_log=redact(resp.code_or_log))
        safe_input = redact(cleaned)
        if resp.spoken_text:
            self._history.append((safe_input[:600], resp.spoken_text[:600]))
            if self._memory is not None:
                try:
                    self._memory.append(safe_input, resp.spoken_text, origin)
                except OSError as exc:
                    _LOG.warning("memory_write_failed err=%s", exc)
        return resp

    async def _run_steps(self, steps: list[tuple[str, str]]) -> tuple[bool, str]:
        if self._on_steps is not None:
            return await self._on_steps(steps)
        details: list[str] = []
        for action, arg in steps:
            ok, detail = await self._on_system_action(action, arg)
            details.append(detail)
            if not ok:
                return False, " ".join(d for d in details if d)
        return True, " ".join(d for d in details if d)

    async def _search_notes(self, text: str) -> str:
        if self._search_provider is None:
            return ""
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._search_provider, text), CONTEXT_TIMEOUT_S)
        except Exception as exc:
            _LOG.warning("vault_search_failed err=%s", exc)
            return ""

    async def _extra_context(self) -> str:
        if self._context_provider is None:
            return ""
        try:
            return await asyncio.wait_for(self._context_provider(), CONTEXT_TIMEOUT_S)
        except Exception as exc:
            _LOG.warning("context_provider_failed err=%s", exc)
            return ""

    async def _window_context(self, cleaned: str) -> tuple[list[tuple[str, str]] | None, str]:
        if self._active is None:
            return None, ""
        try:
            win = await asyncio.wait_for(asyncio.to_thread(self._active.refresh), CONTEXT_TIMEOUT_S)
        except Exception as exc:
            _LOG.warning("active_window_failed err=%s", exc)
            win = self._active.current()
        steps = deictic_steps(cleaned, win) if self._on_system_action is not None else None
        return steps, self._active.context_line()

    def _speech_kwargs(self, on_speech: Callable[[str], None] | None) -> dict[str, object]:
        if on_speech is None or not getattr(self._brain, "streams_speech", False):
            return {}

        def emit(sentence: str) -> None:
            try:
                on_speech(redact(sentence))
            except Exception as exc:
                _LOG.warning("speech_sink_failed err=%s", exc)

        return {"on_speech": emit}

    async def _handle_turn(
        self,
        cleaned: str,
        origin: str,
        attachments: list[str],
        on_speech: Callable[[str], None] | None = None,
    ) -> OrchestratorResponse:
        if self._quick_handler is not None and not attachments:
            try:
                quick = await self._quick_handler(cleaned)
            except Exception as exc:
                _LOG.warning("quick_handler_failed err=%s", exc)
                quick = None
            if quick is not None:
                ok, detail = quick
                if not any(r.status == "running" for r in self._agents.list_tasks()):
                    self._bus.set_state(KittState.IDLE, "")
                return OrchestratorResponse(spoken_text=(detail or t("Tamam.")) if ok else detail, origin=origin)
        steps, window_line = await self._window_context(cleaned)
        if steps:
            ok, detail = await self._run_steps(steps)
            if not any(r.status == "running" for r in self._agents.list_tasks()):
                self._bus.set_state(KittState.IDLE, "")
            return OrchestratorResponse(
                spoken_text=(detail or t("Tamam.")) if ok else detail,
                code_or_log="" if ok else " ".join(f"{a} {b}" for a, b in steps),
                origin=origin,
            )
        try:
            self._bus.set_state(KittState.SEARCHING, "obsidian")
            vault_ctx, extra, found = await asyncio.gather(
                asyncio.to_thread(self._obsidian.build_context_block, cleaned),
                self._extra_context(),
                self._search_notes(cleaned),
            )
            if found:
                vault_ctx = (vault_ctx + "\n\n" + found).strip()
            if self._cfg.app_shortcuts:
                vault_ctx = vault_ctx + "\n\n" + t("Uygulama kısayolları: {names}", names=", ".join(sorted(self._cfg.app_shortcuts))).strip()
            if extra:
                vault_ctx = (vault_ctx + "\n\n" + extra).strip()
            if window_line:
                vault_ctx = (vault_ctx + "\n\n" + window_line).strip()
            merged_attachments = list(dict.fromkeys([*self._context_files, *attachments]))
            self._bus.set_state(KittState.THINKING, self._cfg.manager_brain)
            decision = await self._brain.decide(
                cleaned,
                vault_ctx,
                self._active_summary(),
                self._agents.enabled_agent_names(),
                history=self.history_block(),
                attachments=merged_attachments,
                **self._speech_kwargs(on_speech),
            )
        except Exception as exc:
            self._bus.set_state(KittState.ERROR, str(exc))
            return OrchestratorResponse(
                spoken_text=t("Yönetici beyin yanıt veremedi: {exc}", exc=exc),
                origin=origin,
            )
        await self._open_panels(self._hinted_panels(cleaned, decision))
        if decision.kind == "status":
            self._bus.set_state(KittState.IDLE, "")
            return OrchestratorResponse(
                spoken_text=decision.spoken_reply,
                code_or_log=self._active_summary(),
                origin=origin,
            )
        if decision.kind == "system":
            if self._on_system_action is None:
                ok, detail = False, t("Sistem komutları bu kanalda bağlı değil.")
            elif decision.steps:
                ok, detail = await self._run_steps(decision.steps)
            else:
                ok, detail = await self._on_system_action(decision.system_action, decision.system_arg)
            if not any(r.status == "running" for r in self._agents.list_tasks()):
                self._bus.set_state(KittState.IDLE, "")
            return OrchestratorResponse(
                spoken_text=(detail or decision.spoken_reply) if ok else detail,
                code_or_log="" if ok else f"{decision.system_action} {decision.system_arg}".strip(),
                origin=origin,
            )
        if decision.kind == "cancel":
            ok = await self._agents.cancel(decision.cancel_target)
            msg = (
                t("{target} iptal edildi.", target=decision.cancel_target)
                if ok
                else t("{target} bulunamadı veya zaten bitti.", target=decision.cancel_target)
            )
            self._bus.set_state(KittState.IDLE, "")
            return OrchestratorResponse(spoken_text=msg, origin=origin)
        if decision.kind == "dispatch" and decision.tasks:
            checks = [(spec, classify_action(spec.prompt)) for spec in decision.tasks]
            if classify_action(cleaned).action == SafetyAction.QUARANTINE_DELETE or any(
                c.action == SafetyAction.QUARANTINE_DELETE for _, c in checks
            ):
                if not any(r.status == "running" for r in self._agents.list_tasks()):
                    self._bus.set_state(KittState.IDLE, "")
                return OrchestratorResponse(
                    spoken_text=t(
                        "Kalıcı silme yasak. Dosyayı silmek yerine Desktop\\{folder} klasörüne taşımamı istersen yolu söyle.",
                        folder=quarantine_name(),
                    ),
                    origin=origin,
                )
            gated = [(spec, c) for spec, c in checks if c.action == SafetyAction.REQUIRE_APPROVAL]
            approved_specs: set[int] = set()
            if gated:
                channel_ready = self._on_approval_request is not None and (
                    self._has_approval_channel is None or self._has_approval_channel()
                )
                if not channel_ready:
                    if not any(r.status == "running" for r in self._agents.list_tasks()):
                        self._bus.set_state(KittState.IDLE, "")
                    return OrchestratorResponse(
                        spoken_text=t("Onay kanalı (Telegram) bağlı olmadığı için riskli işlem engellendi."),
                        origin=origin,
                    )
                req_id = uuid.uuid4().hex[:8]
                summary = "\n".join(f"{s.agent or 'ajan'}: {s.prompt}" for s, _ in gated)
                self._bus.set_state(KittState.APPROVAL_WAIT, gated[0][1].matched_rule)
                self._on_approval_request(req_id, summary)
                approved = await self._approval_gate.request_approval(
                    req_id, summary, timeout_s=300.0
                )
                if not approved:
                    if not any(r.status == "running" for r in self._agents.list_tasks()):
                        self._bus.set_state(KittState.IDLE, "")
                    return OrchestratorResponse(
                        spoken_text=t("Onay verilmediği için işlem iptal edildi."),
                        origin=origin,
                    )
                approved_specs = {id(s) for s, _ in gated}
            if decision.turbo and self._on_system_action is not None:
                await self._on_system_action("turbo_boost", "")
            started_lines: list[str] = []
            for spec, _ in checks:
                target_path = spec.project_path
                if not target_path:
                    resolved = self._obsidian.resolve_project(cleaned)
                    target_path = resolved.path if resolved else ""
                rec = await self._agents.submit(
                    spec.agent,
                    target_path,
                    redact(spec.prompt),
                    origin=origin,
                    allow_push=id(spec) in approved_specs,
                )
                started_lines.append(f"{rec.task_id} ({rec.agent})")
            appendix = decision.text_appendix or "\n".join(started_lines)
            return OrchestratorResponse(
                spoken_text=decision.spoken_reply,
                code_or_log=appendix,
                origin=origin,
            )
        if not any(r.status == "running" for r in self._agents.list_tasks()):
            self._bus.set_state(KittState.IDLE, "")
        return OrchestratorResponse(
            spoken_text=decision.spoken_reply,
            code_or_log=decision.text_appendix,
            origin=origin,
        )
