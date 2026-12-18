from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Awaitable, Callable

from kitt.core.apps import AppIndex
from kitt.core.confirm import ConfirmGate
from kitt.core.control_session import ControlSession
from kitt.core.home_assistant import HA_ACTIONS, HomeAssistant
from kitt.core.i18n import t
from kitt.core.pc_settings import POWER_ACTIONS, SETTINGS_ACTIONS, PcSettings
from kitt.core.reminders import REMINDER_ACTIONS, ReminderStore, parse_reminder
from kitt.core.routines import ROUTINE_ACTIONS, format_steps, parse_routine, routine_key
from kitt.core.screen_control import INPUT_ACTIONS, SCREEN_ACTIONS, ScreenControl
from kitt.core.step_labels import step_label
from kitt.core.windows import WINDOW_ACTIONS, WindowControl

_LOG = logging.getLogger("kitt.assistant")
Runner = Callable[[str, str], Awaitable[tuple[bool, str]]]
ASSISTANT_ACTIONS = (
    WINDOW_ACTIONS | SETTINGS_ACTIONS | ROUTINE_ACTIONS | REMINDER_ACTIONS | HA_ACTIONS | SCREEN_ACTIONS
)
MAX_STEPS = 6
CONTROL_ACTIONS = WINDOW_ACTIONS | INPUT_ACTIONS


def _join(parts: list[str]) -> str:
    return " ".join(p for p in parts if p).strip()


class AssistantActions:
    def __init__(
        self,
        windows: WindowControl,
        settings: PcSettings,
        apps: AppIndex,
        reminders: ReminderStore,
        home: HomeAssistant,
        screen: ScreenControl | None,
        routines: dict[str, list[list[str]]],
        save_routines: Callable[[dict[str, list[list[str]]]], None],
        open_target: Callable[[str], None],
        now: Callable[[], datetime] = datetime.now,
        session: ControlSession | None = None,
    ) -> None:
        self.windows = windows
        self.settings = settings
        self.apps = apps
        self.reminders = reminders
        self.home = home
        self.screen = screen
        self.routines = {routine_key(k): v for k, v in routines.items()}
        self._save_routines = save_routines
        self._open = open_target
        self._now = now
        self.confirm = ConfirmGate()
        self.session = session or ControlSession()
        self.runner: Runner | None = None
        self._depth = 0

    def handles(self, action: str) -> bool:
        return action in ASSISTANT_ACTIONS

    async def gate_summary(self, action: str, arg: str) -> str:
        if action in POWER_ACTIONS:
            return self.settings.describe(action)
        if action in INPUT_ACTIONS and self.screen is not None:
            if self.screen.validate_input(action, arg):
                return ""
            return self.screen.describe_input(action, arg)
        if action in ("ha_on", "ha_off", "ha_toggle") and self.home.configured:
            try:
                state = await asyncio.to_thread(self.home.find, arg)
            except Exception:
                return ""
            if state is not None and self.home.is_sensitive(state):
                verb = {"ha_on": t("açmak"), "ha_off": t("kapatmak"), "ha_toggle": t("değiştirmek")}[action]
                return t("{name} cihazını {verb}", name=self.home.label(state), verb=verb)
        return ""

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        summary = await self.gate_summary(action, arg)
        if summary:
            return True, self.confirm.ask(summary, lambda: self.execute(action, arg))
        return await self.execute(action, arg)

    async def run_sequence(self, steps: list[tuple[str, str]]) -> tuple[bool, str]:
        if self.runner is None:
            return False, t("Sistem komutları bu kanalda bağlı değil.")
        with self.session.running():
            return await self._sequence(steps)

    async def _sequence(self, steps: list[tuple[str, str]]) -> tuple[bool, str]:
        details: list[str] = []
        for index, (action, arg) in enumerate(steps[:MAX_STEPS * 2]):
            if self.session.cancelled:
                details.append(t("Durduruldu."))
                if index:
                    details.append(t("{done} adım yapıldı, kalanlar durduruldu.", done=index))
                return False, _join(details)
            summary = await self.gate_summary(action, arg)
            if summary:
                rest = list(steps[index:])
                details.append(self.confirm.ask(summary, lambda rest=rest: self._resume(rest)))
                return True, _join(details)
            self.session.set_step(step_label(action, arg))
            ok, detail = await self.runner(action, arg)
            details.append(detail)
            if not ok:
                if index:
                    details.append(t("{done} adım yapıldı, kalanlar durduruldu.", done=index))
                return False, _join(details)
        return True, _join(details)

    async def _resume(self, steps: list[tuple[str, str]]) -> tuple[bool, str]:
        action, arg = steps[0]
        ok, detail = await self.execute(action, arg)
        if not ok or len(steps) == 1:
            return ok, detail
        ok2, rest = await self.run_sequence(steps[1:])
        return ok2, _join([detail, rest])

    async def execute(self, action: str, arg: str) -> tuple[bool, str]:
        if action not in CONTROL_ACTIONS:
            return await self._execute(action, arg)
        if self.session.cancelled:
            return False, t("Durduruldu.")
        with self.session.running():
            self.session.set_step(step_label(action, arg))
            return await self._execute(action, arg)

    async def _execute(self, action: str, arg: str) -> tuple[bool, str]:
        arg = (arg or "").strip()
        try:
            if action in WINDOW_ACTIONS:
                return await asyncio.to_thread(self.windows.run, action, arg)
            if action in SETTINGS_ACTIONS:
                return await asyncio.to_thread(self.settings.run, action, arg)
            if action in ROUTINE_ACTIONS:
                return await self._routine(action, arg)
            if action in REMINDER_ACTIONS:
                return self._reminder(action, arg)
            if action in HA_ACTIONS:
                return await self._home(action, arg)
            if action in SCREEN_ACTIONS:
                return await self._screen(action, arg)
        except Exception as exc:
            _LOG.warning("assistant_action_failed action=%s err=%s", action, exc)
            return False, t("Komut çalışmadı.")
        return False, t("Bu sistem komutunu tanımıyorum.")

    async def open_app(self, name: str) -> tuple[bool, str]:
        if not name:
            return False, t("Hangi uygulamayı açayım?")
        path = await asyncio.to_thread(self.apps.find, name)
        if path is None:
            return False, t("{name} adında kurulu uygulama bulamadım.", name=name)
        self._open(str(path))
        return True, ""

    async def _routine(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "routine_list":
            if not self.routines:
                return True, t("Kayıtlı rutin yok.")
            return True, t("Rutinler: {names}.", names=", ".join(sorted(self.routines)))
        if action == "routine_save":
            try:
                name, steps = parse_routine(arg)
            except ValueError:
                return False, t("Rutini \"ad: komut arg ; komut arg\" biçiminde ver.")
            if any(a in ROUTINE_ACTIONS for a, _ in steps):
                return False, t("Rutin içinde başka rutin olamaz.")
            self.routines[name] = steps
            self._save_routines(dict(self.routines))
            return True, t("{name} rutini kaydedildi: {steps}.", name=name, steps=format_steps(steps))
        key = routine_key(arg)
        if action == "routine_delete":
            if self.routines.pop(key, None) is None:
                return False, t("{name} adında rutin yok.", name=arg)
            self._save_routines(dict(self.routines))
            return True, t("{name} rutini silindi.", name=key)
        steps = self.routines.get(key)
        if steps is None:
            return False, t("{name} adında rutin yok.", name=arg)
        if self._depth:
            return False, t("Rutin içinde başka rutin olamaz.")
        self._depth += 1
        try:
            return await self.run_sequence([(a, v) for a, v in steps])
        finally:
            self._depth -= 1

    def _reminder(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "reminder_list":
            items = self.reminders.list()
            if not items:
                return True, t("Bekleyen hatırlatma yok.")
            return True, "; ".join(f"{r.at} {r.text} [{r.id}]" for r in items[:8])
        if action == "reminder_delete":
            ok = self.reminders.delete(arg)
            return ok, t("Hatırlatma silindi.") if ok else t("O hatırlatmayı bulamadım.")
        try:
            when, text = parse_reminder(arg, self._now())
        except ValueError:
            return False, t("Hatırlatmayı \"YYYY-AA-GG SS:DD | metin\" biçiminde ver.")
        if when <= self._now():
            return False, t("Bu zaman geçmiş.")
        item = self.reminders.add(when, text)
        return True, t("{at} için hatırlatma kuruldu.", at=item.at)

    async def _home(self, action: str, arg: str) -> tuple[bool, str]:
        if not self.home.configured:
            return False, t("Home Assistant bağlı değil. Ayarlar > Bağlantılar'dan adres ve token gir.")
        try:
            state = await asyncio.to_thread(self.home.find, arg)
        except Exception:
            return False, t("Home Assistant'a ulaşamadım.")
        if state is None:
            return False, t("{name} adında cihaz bulamadım.", name=arg)
        return await asyncio.to_thread(self.home.call, action, state)

    async def _screen(self, action: str, arg: str) -> tuple[bool, str]:
        if self.screen is None:
            return False, t("Ekran kontrolü hazır değil.")
        if action == "screen_look":
            return await self.screen.look(arg)
        if action == "screenshot_save":
            return await asyncio.to_thread(self.screen.save)
        problem = self.screen.validate_input(action, arg)
        if problem:
            return False, problem
        return await asyncio.to_thread(self.screen.run_input, action, arg)

    def due_reminders(self) -> list[str]:
        return [r.text for r in self.reminders.pop_due(self._now())]
