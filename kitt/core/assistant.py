from __future__ import annotations

import asyncio
import inspect
import logging
import time
from datetime import datetime
from typing import Any, Awaitable, Callable

from kitt.core.apps import AppIndex
from kitt.core.badges import BadgeBoard
from kitt.core.confirm import INPUT_CONFIRM_SECONDS, ConfirmGate
from kitt.core.control_session import ControlSession
from kitt.core.home_assistant import HA_ACTIONS, HomeAssistant
from kitt.core.i18n import t
from kitt.core.input_guard import InputGuard
from kitt.core.own_input import InputRefused, OwnInput, is_system_arg
from kitt.core.quick_commands import QuickCommands
from kitt.core.risk import SAFE, STRONG, UNKNOWN, app_key, classify_keys, classify_name, classify_text, judge, normal_level
from kitt.core.pc_settings import POWER_ACTIONS, SETTINGS_ACTIONS, PcSettings
from kitt.core.reminders import REMINDER_ACTIONS, ReminderStore, parse_reminder
from kitt.core.routines import FLOW_ACTIONS, ROUTINE_ACTIONS, fill_steps, format_steps, parse_routine, routine_key, routine_vars, split_run_arg
from kitt.core.screen_control import INPUT_ACTIONS, SCREEN_ACTIONS, ScreenControl
from kitt.core.step_labels import step_label
from kitt.core.ui_tree import UiReader, control_at
from kitt.core.verify import ClickCheck
from kitt.core.windows import WINDOW_ACTIONS, WindowControl, find_window

_LOG = logging.getLogger("kitt.assistant")
Runner = Callable[[str, str], Awaitable[tuple[bool, str]]]
UI_ACTIONS = frozenset({"ui_click", "ui_point", "badges_show", "badges_hide", "badge_click", "own_window"})
ASSISTANT_ACTIONS = (
    WINDOW_ACTIONS | SETTINGS_ACTIONS | ROUTINE_ACTIONS | REMINDER_ACTIONS | HA_ACTIONS | SCREEN_ACTIONS
    | UI_ACTIONS | FLOW_ACTIONS
)
MAX_STEPS = 6
POINTER_ACTIONS = frozenset({"ui_click", "badge_click"})
GUARDED_ACTIONS = INPUT_ACTIONS | POINTER_ACTIONS
CONTROL_ACTIONS = WINDOW_ACTIONS | GUARDED_ACTIONS | {"own_window"}
TREE_ACTIONS = frozenset({"ui_click", "ui_point", "badges_show", "badge_click", "wait_for", "expect"})
OWN_ACTIONS = GUARDED_ACTIONS | TREE_ACTIONS
WAIT_LIMIT_S = 30.0
WAIT_FOR_S = 10.0
WAIT_POLL_S = 0.4

_SERVICE_FOR_ACTION: dict[str, tuple[str, str]] = {
    "mcp_servers": ("mcp", "MCP"),
    "mcp_tools": ("mcp", "MCP"),
    "mcp_call": ("mcp", "MCP"),
    "obs_status": ("obs", "OBS Studio"),
    "obs_record_start": ("obs", "OBS Studio"),
    "obs_record_stop": ("obs", "OBS Studio"),
    "obs_scene": ("obs", "OBS Studio"),
    "obs_replay_save": ("obs", "OBS Studio"),
    "blender_render": ("blender", "Blender"),
    "blender_export": ("blender", "Blender"),
    "blender_camera": ("blender", "Blender"),
    "ae_render": ("adobe", "After Effects / Premiere"),
    "ae_script": ("adobe", "After Effects / Premiere"),
    "premiere_backup": ("adobe", "After Effects / Premiere"),
    "premiere_open": ("adobe", "After Effects / Premiere"),
    "ytdlp_audio": ("ytdlp", "yt-dlp"),
    "ytdlp_video": ("ytdlp", "yt-dlp"),
    "ytdlp_scenes": ("ytdlp", "yt-dlp"),
    "gh_prs": ("github", "GitHub"),
    "gh_issues": ("github", "GitHub"),
    "gh_runs": ("github", "GitHub"),
    "gh_release": ("github", "GitHub"),
    "gmail_unread": ("gmail", "Gmail"),
    "gmail_search": ("gmail", "Gmail"),
    "gmail_draft": ("gmail", "Gmail"),
    "gmail_send": ("gmail", "Gmail"),
    "spotify_now": ("spotify", "Spotify"),
    "spotify_play": ("spotify", "Spotify"),
    "spotify_queue": ("spotify", "Spotify"),
    "spotify_playlist": ("spotify", "Spotify"),
    "discord_send": ("discord", "Discord"),
    "tasks_external_list": ("tasks", "Tasks"),
    "tasks_external_add": ("tasks", "Tasks"),
    "everything_find": ("everything", "Everything"),
    "powertoys_run": ("powertoys", "PowerToys Run"),
    "resolve_import": ("resolve", "DaVinci Resolve"),
    "resolve_timeline": ("resolve", "DaVinci Resolve"),
    "resolve_lut": ("resolve", "DaVinci Resolve"),
    "resolve_render": ("resolve", "DaVinci Resolve"),
    "resolve_cut_silence": ("resolve", "DaVinci Resolve"),
    "resolve_place": ("resolve", "DaVinci Resolve"),
    "cdp_tabs": ("cdp", "Browser CDP"),
    "cdp_switch": ("cdp", "Browser CDP"),
    "cdp_read": ("cdp", "Browser CDP"),
    "cdp_fill": ("cdp", "Browser CDP"),
}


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
        approval: Callable[[], str] = lambda: "every",
        ui: UiReader | None = None,
        guard: InputGuard | None = None,
        badges: BadgeBoard | None = None,
        check: ClickCheck | None = None,
        quick_commands: QuickCommands | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] | None = None,
        tools: list[Any] | None = None,
        service_enabled: Callable[[str], bool] | None = None,
        own: OwnInput | None = None,
    ) -> None:
        self.own = own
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
        self._approval = approval
        self.ui = ui or UiReader(None)
        self.guard = guard or InputGuard()
        self.badges = badges or BadgeBoard()
        self.check = check
        self.quick_commands = quick_commands or QuickCommands()
        self._sleep = sleep
        self._clock = clock or time.monotonic
        self._words = False
        self._paused = False
        self.missed_target = False
        self.tools: dict[str, Any] = {}
        self._service_enabled = service_enabled
        for tool in tools or []:
            self.add_tool(tool)

    def _disabled_message(self, action: str) -> str:
        if self._service_enabled is None:
            return ""
        pair = _SERVICE_FOR_ACTION.get(action)
        if pair is None:
            return ""
        service_id, label = pair
        if not self._service_enabled(service_id):
            return t("{name} servisi kapalı. Servisler panelinden açabilirsin.", name=label)
        return ""

    def add_tool(self, tool: Any) -> None:
        for action in tool.actions:
            self.tools[action] = tool

    def handles(self, action: str) -> bool:
        return action in ASSISTANT_ACTIONS or action in self.tools

    async def gate_summary(self, action: str, arg: str) -> str:
        return (await self.gate(action, arg))[0]

    def level(self) -> str:
        try:
            return normal_level(self._approval())
        except Exception:
            return "every"

    def _owning(self) -> bool:
        return self.own is not None and self.own.enabled()

    async def _pick(self, action: str, arg: str) -> int:
        if not self._owning() or action not in OWN_ACTIONS:
            return 0
        point, handle = None, 0
        if self.screen is not None and action.startswith("mouse_") and arg.strip():
            point, handle = self.screen.point_of(arg), self.screen.map_window
        elif action == "badge_click":
            handle = self.badges.window
        return await asyncio.to_thread(self.own.pick, point, handle)

    def _start(self) -> None:
        if self.own is not None and not self.session.busy:
            self.own.release()

    def _app(self) -> str:
        try:
            win = self.windows.foreground()
            if self.own is not None and self.own.leased():
                win = self.windows.describe(self.own.window())
        except Exception:
            return ""
        return app_key(win.process) if win is not None else ""

    async def _input_effect(self, action: str, arg: str) -> str:
        if action == "key_combo":
            return classify_keys(arg, self._app())
        if action in ("type_text", "paste_text"):
            return classify_text(arg, self._app())
        if action in ("scroll", "mouse_hover", "screen_label"):
            return SAFE
        point = self.screen.point_of(arg) if self.screen is not None else None
        name = await self.ui.name_at(*point) if point is not None else ""
        return classify_name(name) if name else UNKNOWN

    async def gate(self, action: str, arg: str) -> tuple[str, bool]:
        if self._disabled_message(action):
            return "", False
        try:
            await self._pick(action, arg)
        except InputRefused:
            return "", False
        if action in POWER_ACTIONS:
            return self.settings.describe(action), False
        if action == "badge_click":
            return await self._badge_gate(arg)
        if action in self.tools:
            tool = self.tools[action]
            summary = await asyncio.to_thread(tool.describe, action, arg)
            if summary:
                if action in getattr(tool, "always_confirm", ()):
                    return summary, False
                if judge(UNKNOWN, self.level(), self._words).ask:
                    return summary, False
            return "", False
        if action == "ui_click":
            control = await self.ui.find(arg) if self.ui.available else None
            if control is None:
                return "", False
            effect = classify_name(control.name)
            verdict = judge(effect, self.level(), self._words)
            if not verdict.ask:
                return "", False
            return t("\"{name}\" öğesine basmak", name=control.name), verdict.strong
        if action in INPUT_ACTIONS and self.screen is not None:
            if self.screen.validate_input(action, arg):
                return "", False
            verdict = judge(await self._input_effect(action, arg), self.level(), self._words)
            if not verdict.ask:
                return "", False
            return self.screen.describe_input(action, arg), verdict.strong
        if action in ("ha_on", "ha_off", "ha_toggle") and self.home.configured:
            try:
                state = await asyncio.to_thread(self.home.find, arg)
            except Exception:
                return "", False
            if state is not None and self.home.is_sensitive(state):
                verb = {"ha_on": t("açmak"), "ha_off": t("kapatmak"), "ha_toggle": t("değiştirmek")}[action]
                return t("{name} cihazını {verb}", name=self.home.label(state), verb=verb), False
        return "", False

    async def _badge_gate(self, arg: str) -> tuple[str, bool]:
        try:
            number = int(arg)
        except ValueError:
            return "", False
        control, _ = self.badges.peek(number, await self.ui.window())
        if control is None:
            return "", False
        self.badges.highlight(number)
        strong = classify_name(control.name) in STRONG
        return t("{n} numaralı öğeye ({name}) tıklamak", n=number, name=control.name or "?"), strong

    def _ask(self, action: str, summary: str, strong: bool, run: Callable[[], Awaitable[tuple[bool, str]]]) -> str:
        ttl = INPUT_CONFIRM_SECONDS if action in GUARDED_ACTIONS else None
        return self.confirm.ask(summary, self._same_window(run), ttl=ttl, strong=strong)

    def _same_window(self, run: Callable[[], Awaitable[tuple[bool, str]]]) -> Callable[[], Awaitable[tuple[bool, str]]]:
        target = self.own.target if self.own is not None else None
        if target is None:
            return run

        async def resume() -> tuple[bool, str]:
            with self.session.holding():
                if not self.own.resume(target):
                    return False, t("Çalıştığım pencere kapandı.")
                return await run()

        return resume

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        self._start()
        summary, strong = await self.gate(action, arg)
        if summary:
            return True, self._ask(action, summary, strong, lambda: self.execute(action, arg))
        return await self.execute(action, arg)

    async def run_sequence(self, steps: list[tuple[str, str]], user_words: bool = False) -> tuple[bool, str]:
        if self.runner is None:
            return False, t("Sistem komutları bu kanalda bağlı değil.")
        self._start()
        words, self._words = self._words, user_words or self._words
        try:
            with self.session.running():
                return await self._sequence(steps)
        finally:
            self._words = words

    async def quick(self, text: str) -> tuple[bool, str] | None:
        match = self.quick_commands.match(text)
        if match is None:
            return None
        if match.fallback and any(a in TREE_ACTIONS for a, _ in match.steps) and not self.ui.available:
            return None
        self.missed_target = False
        ok, detail = await self.run_sequence(match.steps, user_words=True)
        if not ok and match.fallback and self.missed_target:
            return None
        self.quick_commands.done(match.steps, ok)
        return ok, detail

    async def _sequence(self, steps: list[tuple[str, str]]) -> tuple[bool, str]:
        details: list[str] = []
        for index, (action, arg) in enumerate(steps[:MAX_STEPS * 2]):
            if self.session.cancelled:
                details.append(t("Durduruldu."))
                if index:
                    details.append(t("{done} adım yapıldı, kalanlar durduruldu.", done=index))
                return False, _join(details)
            summary, strong = await self.gate(action, arg)
            if summary:
                rest = list(steps[index:])
                details.append(self._ask(action, summary, strong, lambda rest=rest, words=self._words: self._resume(rest, words)))
                return True, _join(details)
            self.session.set_step(step_label(action, arg))
            self._paused = False
            ok, detail = await self.runner(action, arg)
            details.append(detail)
            if not ok and self._paused:
                rest = list(steps[index:])
                if index:
                    details.append(t("{done} adım yapıldı.", done=index))
                details.append(self.confirm.ask(
                    t("kalan {n} adıma devam etmek", n=len(rest)),
                    self._same_window(lambda rest=rest, words=self._words: self._carry_on(rest, words)),
                ))
                return True, _join(details)
            if not ok:
                if index:
                    details.append(t("{done} adım yapıldı, kalanlar durduruldu.", done=index))
                return False, _join(details)
        return True, _join(details)

    async def _carry_on(self, steps: list[tuple[str, str]], words: bool) -> tuple[bool, str]:
        self.guard.settle()
        return await self.run_sequence(steps, words)

    async def _resume(self, steps: list[tuple[str, str]], words: bool = False) -> tuple[bool, str]:
        action, arg = steps[0]
        ok, detail = await self.execute(action, arg)
        if not ok or len(steps) == 1:
            return ok, detail
        ok2, rest = await self.run_sequence(steps[1:], words)
        return ok2, _join([detail, rest])

    async def execute(self, action: str, arg: str) -> tuple[bool, str]:
        with self.session.doing(action):
            return await self._controlled(action, arg)

    async def _controlled(self, action: str, arg: str) -> tuple[bool, str]:
        if action not in CONTROL_ACTIONS:
            return await self._execute(action, arg)
        if self.session.cancelled:
            return False, t("Durduruldu.")
        if not self.session.active:
            self.guard.settle()
        with self.session.running():
            self.session.set_step(step_label(action, arg))
            try:
                window = await self._pick(action, arg)
            except InputRefused as exc:
                return False, str(exc)
            shared = not window or window == self.own.foreground() or (action == "key_combo" and is_system_arg(arg))
            if action in GUARDED_ACTIONS and shared:
                problem = await self.guard.before(action)
                if problem:
                    self._paused = True
                    return False, problem
            try:
                return await self._execute(action, arg)
            finally:
                self.guard.settle()

    async def _execute(self, action: str, arg: str) -> tuple[bool, str]:
        arg = (arg or "").strip()
        try:
            if action in WINDOW_ACTIONS:
                if self._owning() and action != "window_list":
                    self.own.release()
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
            if action in UI_ACTIONS:
                return await self._ui(action, arg)
            if action in FLOW_ACTIONS:
                await self._pick(action, arg)
                return await self._flow(action, arg)
            if action in self.tools:
                blocked = self._disabled_message(action)
                if blocked:
                    return False, blocked
                run = self.tools[action].run
                if inspect.iscoroutinefunction(run):
                    return await run(action, arg)
                return await asyncio.to_thread(run, action, arg)
        except InputRefused as exc:
            return False, str(exc)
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
            names = routine_vars(steps)
            if names:
                return True, t("{name} rutini kaydedildi: {steps}. Değişkenler: {vars}.", name=name, steps=format_steps(steps), vars=", ".join(names))
            return True, t("{name} rutini kaydedildi: {steps}.", name=name, steps=format_steps(steps))
        key = routine_key(arg)
        if action == "routine_delete":
            if self.routines.pop(key, None) is None:
                return False, t("{name} adında rutin yok.", name=arg)
            self._save_routines(dict(self.routines))
            return True, t("{name} rutini silindi.", name=key)
        name, values = split_run_arg(arg)
        steps = self.routines.get(routine_key(name))
        if steps is None:
            return False, t("{name} adında rutin yok.", name=name)
        if self._depth:
            return False, t("Rutin içinde başka rutin olamaz.")
        try:
            filled = fill_steps(steps, values)
        except KeyError as exc:
            return False, t("{name} rutini için {var} değeri gerekli.", name=routine_key(name), var=exc.args[0])
        self._depth += 1
        try:
            return await self.run_sequence([(a, v) for a, v in filled])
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
        if action == "screen_label":
            return self.screen.show_label(arg)
        problem = self.screen.validate_input(action, arg)
        if problem:
            return False, problem
        if action == "mouse_click":
            point = self.screen.point_of(arg)
            if point is not None:
                if self._owning() and not await asyncio.to_thread(self.own.hears, *point):
                    control = control_at(await self.ui.controls(), *point)
                    if control is not None and control.invokable:
                        self.screen.point_at(*point)
                        if await self.ui.invoke(control):
                            return True, ""
                return await self._click(point, lambda: self.screen.run_input(action, arg))
        if action in ("type_text", "paste_text", "scroll") and self._owning() and self.screen.consent.allowed():
            before, _ = await asyncio.to_thread(self.own.capture)
            await asyncio.to_thread(self.screen.run_input, action, arg)
            for _ in range(5):
                await self._sleep(0.2)
                after, _ = await asyncio.to_thread(self.own.capture)
                if before.size != after.size or before.tobytes() != after.tobytes():
                    return True, ""
            if action == "scroll":
                return False, t("Kaydırdım ama pencere kıpırdamadı; sayfanın sonu olabilir.")
            return False, t("Yazdım ama pencerede bir değişiklik görmedim.")
        return await asyncio.to_thread(self.screen.run_input, action, arg)

    async def _click(self, point: tuple[int, int], press: Callable[[], object]) -> tuple[bool, str]:
        watch = self.check is not None and self.screen is not None and self.screen.consent.allowed()
        before = await self.check.snap(*point) if watch else None
        await asyncio.to_thread(press)
        if watch and not await self.check.saw_change(before, *point):
            return False, t("Tıkladım ama ekranda bir değişiklik görmedim.")
        return True, ""

    async def _press(self, control) -> tuple[bool, str]:
        if self._owning() and self.screen is not None:
            self.screen.point_at(*control.center)
        by_mouse = self._owning() and await asyncio.to_thread(self.own.hears, *control.center)
        if control.invokable and not by_mouse and await self.ui.invoke(control):
            return True, ""
        if self.screen is None:
            return False, t("Ekran kontrolü hazır değil.")
        return await self._click(control.center, lambda: self.screen.click_at(*control.center))

    async def _ui(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "badges_hide":
            self.badges.hide()
            return True, ""
        if action == "own_window":
            return await self._own_window(arg)
        if not self.ui.available:
            self.missed_target = True
            return False, t("Bu bilgisayarda arayüz ağacını okuyamıyorum.")
        if action == "badges_show":
            count = self.badges.show(await self.ui.controls(), await self.ui.window())
            if not count:
                return False, t("Bu pencerede numaralanacak öğe bulamadım.")
            return True, t("{n} öğe numaralandı. Örneğin \"3'e tıkla\" de.", n=count)
        if action == "badge_click":
            try:
                number = int(arg)
            except ValueError:
                return False, t("Bu girdiyi anlayamadım.")
            control, reason = self.badges.pick(number, await self.ui.window())
            if control is None:
                if reason == "missing":
                    return False, t("{n} numaralı öğe yok.", n=number)
                if reason == "window":
                    return False, t("Pencere değişti, numaraları yeniden göster.")
                return False, t("Numaraların süresi doldu, yeniden \"numaraları göster\" de.")
            self.badges.hide()
            return await self._press(control)
        control = await self.ui.find(arg)
        if control is None:
            self.missed_target = True
            return False, t("Ekranda \"{name}\" diye bir şey bulamadım.", name=arg)
        if action == "ui_point":
            if self.screen is not None:
                self.screen.point_at(*control.center)
            return True, t("\"{name}\" burada.", name=control.name)
        return await self._press(control)

    async def _own_window(self, arg: str) -> tuple[bool, str]:
        if not self._owning():
            return await asyncio.to_thread(self.windows.run, "window_focus", arg)
        win = find_window(await asyncio.to_thread(self.windows.windows), arg)
        if win is None:
            return False, t("{name} adında açık pencere bulamadım.", name=arg or "?")
        if not await asyncio.to_thread(self.own.bind, win.handle):
            return False, t("Çalışacağım pencereyi bulamadım.")
        return True, t("{name} penceresinde kendi farem ve klavyemle çalışıyorum.", name=win.title)

    async def _flow(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "wait":
            try:
                seconds = float((arg or "1").replace(",", "."))
            except ValueError:
                return False, t("Bu girdiyi anlayamadım.")
            remaining = max(0.0, min(seconds, WAIT_LIMIT_S))
            while remaining > 0:
                if self.session.cancelled:
                    return False, t("Durduruldu.")
                step = min(0.25, remaining)
                await self._sleep(step)
                remaining -= step
            return True, ""
        if not self.ui.available:
            return False, t("Bu bilgisayarda arayüz ağacını okuyamıyorum.")
        if action == "expect":
            if await self.ui.find(arg) is None:
                return False, t("Beklenen \"{name}\" ekranda yok.", name=arg)
            return True, ""
        start = self._clock()
        while True:
            if await self.ui.find(arg) is not None:
                return True, ""
            if self.session.cancelled:
                return False, t("Durduruldu.")
            if self._clock() - start >= WAIT_FOR_S:
                return False, t("\"{name}\" görünmedi.", name=arg)
            await self._sleep(WAIT_POLL_S)

    def due_reminders(self) -> list[str]:
        return [r.text for r in self.reminders.pop_due(self._now())]
