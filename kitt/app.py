from __future__ import annotations

import asyncio
import base64
import json
import logging
import sys
import threading
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from kitt.agents.manager import AgentManager
from kitt.brain.obsidian import ObsidianContextReader
from kitt.brain.providers import CONFIRM_PREFIX, AnthropicBrain, create_brain
from kitt.brain.vault_search import VaultSearch
from kitt.channels.telegram_bot import TelegramChannel
from kitt.config import KittConfig, default_config_path, load_config, save_config
from kitt.core.events import EventBus, KittState
from kitt.core.apps import AppIndex
from kitt.core.assistant import AssistantActions
from kitt.core.calendar_actions import CALENDAR_ACTIONS, CalendarActions
from kitt.core.home_assistant import HomeAssistant
from kitt.core.pc_settings import PcSettings
from kitt.core.proactive import BriefClock, MeetingWatch, UpcomingEvents, parse_hhmm
from kitt.core.reminders import ReminderStore
from kitt.core.badges import BadgeBoard
from kitt.core.control_session import ControlSession
from kitt.core.esc_watch import EscWatcher
from kitt.core.input_guard import InputGuard, KeyCounter, Win32Probe
from kitt.core.own_input import default_own_input
from kitt.core.ui_tree import UiReader, default_tree
from kitt.core.verify import ClickCheck, grab_region
from kitt.core.app_api import PhotoshopTool, ResolveTool, connect_resolve
from kitt.core.browser import BrowserTool
from kitt.core.creative_tools import AdobeTool, BlenderTool, YtDlpTool
from kitt.core.dev_tools import DiscordTool, ExternalTasksTool, GitHubTool, GmailTool, SpotifyTool
from kitt.core.file_tools import FileTools
from kitt.core.jobs import JobBoard
from kitt.core.mcp_client import McpTool
from kitt.core.media import MediaFinder, MediaTool
from kitt.core.obs import ObsTool
from kitt.core.windows_tools import BrowserCdpTool, EverythingSearch, EverythingTool, PowerToysRunTool
from kitt.core.task_inbox import TaskInbox
from kitt.core.step_labels import is_pointer_action, pointer_status, step_label
from kitt.core.screen_control import ScreenControl, Win32Input
from kitt.core.windows import WindowControl, find_window
from kitt.core.active_window import ActiveWindow
from kitt.core.focus import FocusMode
from kitt.core.gcal import GoogleCalendar
from kitt.core.memory import ConversationLog
from kitt.core.naming import fill, set_user_name
from kitt.core.quips import Quips, idle_seconds
from kitt.core.orchestrator import KittOrchestrator
from kitt.core.rules import RedactingFilter, redact
from kitt.core.safety import ApprovalGate
from kitt.core.screen import capture_screen
from kitt.core.system_actions import SystemActions
from kitt.core.waiting import SpeechFeed, unspoken, waiting_cues
from kitt.rgb.openrgb_client import OpenRgbController, resolve_party_color
from kitt.ui.hud import ALIASES, KINDS, LAYOUTS, POSITIONS, SIZES, HudManager, norm, parse_target, system_summary
from kitt.ui.hud_more import fetch_weather, weather_summary
from kitt.ui.hud_tools import CROPS, IMAGE_OPS
from kitt.ui.orb_window import OrbWindow
from kitt.ui.caption import CaptionBar
from kitt.ui.control_overlay import LINGER_MS, STOPPED_MS, ControlOverlay
from kitt.ui.orb_dock import DOCK_HEADROOM
from kitt.ui.pet import PET_MODES, SPRITES_PATH, PetWindow, load_sprites
from kitt.ui.consent_dialog import ask_screen_consent
from kitt.ui.settings_dialog import SettingsDialog
from kitt.voice.audio import SILENCE_STOP_S, WAKE_SILENCE_S, MicRecorder
from kitt.voice.hotkey import HotkeyListener
from kitt.voice.stt import LocalWhisperSTT
from kitt.voice.party import PartyAnalyzer
from kitt.voice.tts import KittTTS
from kitt.voice.wake_word import WakeWordListener, is_stop_command
from kitt.core.i18n import set_language, t

_LOG = logging.getLogger("kitt.app")
_BRIEF_PROMPT = (
    "Günün ilk açılışı. Bana kısa bir günaydın özeti ver: dünkü konuşmalardan yarım kalan işler, "
    "aktif projeler ve bugün öne almam gereken tek şey. En fazla üç cümle."
)
_SCREEN_PROMPT = "Ekrana bak; ne gördüğünü ve dikkat etmem gereken bir şey varsa kısaca söyle."


def _setup_logging() -> None:
    root = logging.getLogger("kitt")
    if root.handlers:
        return
    log_path = default_config_path().parent / "kitt.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(RedactingFilter())
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    libs = logging.FileHandler(log_path, encoding="utf-8")
    libs.setLevel(logging.WARNING)
    libs.setFormatter(handler.formatter)
    libs.addFilter(RedactingFilter())
    libs.addFilter(lambda record: not record.name.startswith("kitt"))
    logging.getLogger().addHandler(libs)
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


APP_ICON = Path(__file__).resolve().parent.parent / "assets" / "kitt.ico"
POINTER_LEAD_S = 0.18
CREATIVE_SERVICES = ("blender", "adobe", "resolve", "ytdlp")


def _build_tray_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(18, 22, 32))
    painter.setPen(QColor(46, 118, 238))
    painter.drawEllipse(4, 4, 56, 56)
    painter.setBrush(QColor(220, 28, 38))
    painter.setPen(QColor(255, 86, 86))
    painter.drawEllipse(20, 20, 24, 24)
    painter.end()
    return QIcon(pix)


class KittApplication:
    def __init__(
        self,
        config_path: Path | None = None,
        register_hotkey: bool = True,
    ) -> None:
        self._config_path = config_path
        self.cfg: KittConfig = load_config(config_path)
        set_language(self.cfg.language)
        set_user_name(self.cfg.user_name)
        self.bus = EventBus()
        self.approval_gate = ApprovalGate()
        self.obsidian = ObsidianContextReader(self.cfg.obsidian_vault_path)
        self.brain = create_brain(self.cfg)
        self.stt = LocalWhisperSTT(engine=self.cfg.stt_engine)
        self.tts = KittTTS(self.cfg, self.bus)
        self.rgb = OpenRgbController(self.cfg, self.bus, threaded=True)
        self.agents = AgentManager(
            self.cfg, self.bus, on_notify=self._on_agent_notify, on_spoken=self._on_agent_spoken
        )
        self.memory = ConversationLog(self.cfg.obsidian_vault_path)
        self.system = SystemActions(self.cfg.app_shortcuts)
        self.focus = FocusMode()
        self._focus_timer: asyncio.TimerHandle | None = None
        self._focus_planned = 0.0
        self._tg_held: list[str] = []
        self.quips = Quips()
        self.party = PartyAnalyzer(
            self.bus.emit_amplitude,
            self.bus.emit_spectrum,
            is_paused=lambda: self.tts.is_busy or self._recording,
        )
        self._idle_task: asyncio.Task[None] | None = None
        self.calendar = GoogleCalendar(self.cfg.google_client_path, self.cfg.google_calendar_id)
        self.calendar_actions = CalendarActions(self.calendar, self._show_calendar)
        self.vault_search = VaultSearch(self.cfg.obsidian_vault_path)
        self.home = HomeAssistant(self.cfg.ha_url, self.cfg.ha_token)
        self.control = ControlSession(self._persona)
        self.control.subscribe(self._on_control_change)
        self.control.on_cancel(self._on_control_cancel)
        self.control.on_step(self._on_control_step)
        self.control.on_activity(self._sync_pointer_status)
        self.bus.subscribe_state(lambda _state, _detail: self._sync_pointer_status())
        self._keys = KeyCounter()
        self._esc = EscWatcher(self._on_escape_key, on_confirm=self._confirm_key, counter=self._keys)
        self._overlay: ControlOverlay | None = None
        shared_input = Win32Input(lambda: self.control.cancelled)
        self.own_input = default_own_input(lambda: self.cfg.own_pointer, lambda: self.control.cancelled, shared_input)
        self.screen_control = ScreenControl(
            self._ask_screen_consent,
            self._look_at,
            input_backend=shared_input,
            own=self.own_input,
            capture_guard=self._capture_guard,
            on_point=self._point_overlay,
            point_delay=POINTER_LEAD_S,
            on_label=self._label_overlay,
        )
        self.inbox = TaskInbox(on_stop=self.control.cancel)
        self.jobs = JobBoard(on_done=self._notify)
        self.everything = EverythingSearch(
            lambda: self._is_service_enabled("everything"),
            lambda: self.cfg.everything_path,
        )
        self.powertoys = PowerToysRunTool()
        self.files = FileTools(fast_find=self.everything.search)
        self.mcp = McpTool(lambda: self.cfg.mcp_servers, is_enabled=self._is_service_enabled)
        self.obs = ObsTool(lambda: (self.cfg.obs_host, self.cfg.obs_port, self.cfg.obs_password))
        self.github = GitHubTool(lambda: (self.cfg.github_repo, self.cfg.github_token))
        self.gmail = GmailTool(lambda: self.cfg.google_client_path)
        self.spotify = SpotifyTool(lambda: (self.cfg.spotify_client_id, self.cfg.spotify_client_secret))
        self.discord = DiscordTool(lambda: self.cfg.discord_webhook)
        self.ext_tasks = ExternalTasksTool(
            lambda: {
                "notion_token": self.cfg.notion_token,
                "notion_database_id": self.cfg.notion_database_id,
                "linear_api_key": self.cfg.linear_api_key,
                "linear_team_id": self.cfg.linear_team_id,
                "todoist_token": self.cfg.todoist_token,
                "disabled": list(self.cfg.disabled_services),
            }
        )
        self.cdp = BrowserCdpTool(lambda: self.cfg.cdp_port)
        self.assistant = AssistantActions(
            windows=WindowControl(),
            settings=PcSettings(),
            apps=AppIndex(),
            reminders=ReminderStore((self._config_path or default_config_path()).parent / "reminders.json"),
            home=self.home,
            screen=self.screen_control,
            routines=self.cfg.routines,
            save_routines=self._save_routines,
            open_target=self._open_target,
            session=self.control,
            approval=lambda: self.cfg.control_approval,
            ui=UiReader(default_tree(self.own_input)),
            own=self.own_input,
            guard=InputGuard(Win32Probe(self._keys) if sys.platform == "win32" else None),
            badges=BadgeBoard(on_marks=self._show_marks),
            check=ClickCheck(grab=self._grab_near),
            service_enabled=self._is_service_enabled,
            tools=[
                self.files,
                self.jobs,
                BrowserTool(self._open_target),
                ResolveTool(self.files, self.jobs, connect=lambda: connect_resolve(self.cfg.resolve_path), segments=self.stt.segments),
                PhotoshopTool(self.files, self.jobs),
                MediaTool(self.files, self.jobs, MediaFinder(lambda path, q: self._look_at(Path(path), q)), self.stt.segments),
                self.mcp,
                self.obs,
                BlenderTool(self.files, self.jobs, lambda: self.cfg.blender_path),
                AdobeTool(self.files, self.jobs, lambda: self.cfg.aerender_path, lambda: self.cfg.premiere_path),
                YtDlpTool(self.files, self.jobs),
                self.github,
                self.gmail,
                self.spotify,
                self.discord,
                self.ext_tasks,
                EverythingTool(self.files, self.everything),
                self.powertoys,
                self.cdp,
            ],
        )
        self.assistant.runner = self._run_system_action
        self.assistant.confirm.listeners.append(self._sync_esc)
        self.assistant.confirm.listeners.append(self._sync_waiting)
        self.active_window = ActiveWindow(self.assistant.windows.foreground)
        self.meetings = MeetingWatch(int(self.cfg.meeting_reminder_minutes))
        self.upcoming = UpcomingEvents()
        self.calendar_actions.listeners.append(self.upcoming.invalidate)
        self.brief_clock = BriefClock(self.cfg.morning_brief_time, self._claim_brief_today)
        self._proactive_task: asyncio.Task[None] | None = None
        self._wake: WakeWordListener | None = None
        self._cue_active = False
        self._act_wake = None
        self._consent_box = None
        self._attach_brain_tools(self.brain)
        self.orchestrator = KittOrchestrator(
            cfg=self.cfg,
            bus=self.bus,
            brain=self.brain,
            obsidian=self.obsidian,
            agents=self.agents,
            approval_gate=self.approval_gate,
            on_approval_request=self._on_approval_request,
            has_approval_channel=lambda: self.telegram.is_running,
            memory=self.memory,
            on_system_action=self._run_system_action,
            context_provider=self.calendar_actions.context_block,
            search_provider=self.vault_search.context_block,
            confirm_handler=self._resolve_confirmation,
            panel_hints=self.calendar_actions.panel_hints,
            history_turns=self.cfg.brain_history_turns,
            on_steps=self.assistant.run_sequence,
            active_window=self.active_window,
            quick_handler=self.assistant.quick,
            task_inbox=self.inbox,
        )
        self.telegram = TelegramChannel(
            cfg=self.cfg,
            orchestrator=self.orchestrator,
            stt=self.stt,
            tts=self.tts,
            approval_gate=self.approval_gate,
        )
        self._recorder = MicRecorder(on_amplitude=self.bus.emit_amplitude, on_silence=self._finish_recording)
        self._recording = False
        self._rec_lock = threading.Lock()
        self._register_hotkey = register_hotkey
        self._hotkey: HotkeyListener | None = None
        self._screen_hotkey: HotkeyListener | None = None
        self._pending_attachments: list[str] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._bg_thread: threading.Thread | None = None
        self._bg_ready = threading.Event()
        self._stop_bg = threading.Event()
        self._vram_task: asyncio.Task[None] | None = None
        self._orb: OrbWindow | None = None
        self._pet: PetWindow | None = None
        self._caption: CaptionBar | None = None
        self._act_silent = None
        self._gui: _GuiCall | None = None
        self._hud: HudManager | None = None
        self._tray: QSystemTrayIcon | None = None
        self._shutdown_done = False

    def _schedule(self, coro) -> None:
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, self._loop)
        else:
            coro.close()

    def _open_target(self, target: str) -> None:
        import os

        os.startfile(target)

    def _save_routines(self, routines: dict[str, list[list[str]]]) -> None:
        self.cfg.routines = routines
        save_config(self.cfg, self._config_path)

    async def _resolve_confirmation(self, text: str, spoken: bool = False) -> str | None:
        self.control.reset()
        handled = await self.calendar_actions.resolve_confirmation(text)
        if handled:
            return handled
        return await self.assistant.confirm.resolve(text, spoken=spoken)

    def _confirm_key(self) -> bool:
        if not self.assistant.confirm.needs_key():
            return False
        self._schedule(self._confirm_by_key())
        return True

    async def _confirm_by_key(self) -> None:
        self.control.reset()
        text = await self.assistant.confirm.resolve_key()
        if not text:
            return
        self._caption_reply(text)
        await self.tts.speak_desktop(text)

    def _grab_near(self, box: tuple[int, int, int, int]):
        own = self.own_input
        return own.region(box) if own is not None and own.leased() else grab_region(box)

    def _names_window(self, name: str):
        names = [name, Path(self.cfg.app_shortcuts.get(name.strip().lower(), name)).stem]

        def matches(hwnd: int) -> bool:
            found = [w for w in self.assistant.windows.windows() if w.handle == hwnd]
            return any(find_window(found, item) is not None for item in names)

        return matches

    def _on_escape_key(self) -> bool:
        if self.control.active:
            elsewhere = self.own_input is not None and self.own_input.leased() and self.own_input.foreground() != self.own_input.window()
            return self.control.cancel() and not elsewhere
        assistant = getattr(self, "assistant", None)
        if assistant is not None and assistant.confirm.needs_key():
            assistant.confirm.clear()
            return True
        return False

    def _sync_esc(self) -> None:
        if sys.platform != "win32":
            return
        assistant = getattr(self, "assistant", None)
        want = self.control.active or (assistant is not None and assistant.confirm.needs_key())
        if want:
            self._esc.arm()
        else:
            self._esc.disarm()

    def _point_overlay(self, x: int, y: int) -> None:
        if self._overlay is not None:
            self._overlay.point_to(x, y, self.own_input is not None and self.own_input.leased())

    def _label_overlay(self, text: str) -> None:
        if self._overlay is not None:
            self._overlay.show_label(text)

    def _is_service_enabled(self, service_id: str) -> bool:
        disabled = set(self.cfg.disabled_services)
        if service_id == "everything":
            return bool(self.cfg.everything_enabled) and "everything" not in disabled
        if service_id == "powertoys":
            return bool(self.cfg.powertoys_enabled) and "powertoys" not in disabled
        if service_id.startswith("mcp:"):
            return "mcp" not in disabled and service_id not in disabled
        if service_id.startswith("tasks:"):
            return "tasks" not in disabled and service_id not in disabled
        if service_id in CREATIVE_SERVICES:
            return "creative" not in disabled and service_id not in disabled
        return service_id not in disabled

    def _on_service_toggle(self, service_id: str, enabled: bool) -> None:
        disabled = set(self.cfg.disabled_services)
        if service_id == "mcp:*":
            disabled.discard("mcp")
            for name in self.cfg.mcp_servers:
                key = f"mcp:{name}"
                if enabled:
                    disabled.discard(key)
                else:
                    disabled.add(key)
        elif service_id == "tasks:*":
            disabled.discard("tasks")
            for sub in ("tasks:notion", "tasks:linear", "tasks:todoist"):
                if enabled:
                    disabled.discard(sub)
                else:
                    disabled.add(sub)
        elif service_id == "creative:*":
            disabled.discard("creative")
            for sub in CREATIVE_SERVICES:
                if enabled:
                    disabled.discard(sub)
                else:
                    disabled.add(sub)
        else:
            if service_id == "everything":
                self.cfg.everything_enabled = enabled
            if service_id == "powertoys":
                self.cfg.powertoys_enabled = enabled
            if service_id.startswith("mcp:") and enabled:
                disabled.discard("mcp")
            if service_id.startswith("tasks:") and enabled:
                disabled.discard("tasks")
            if service_id in CREATIVE_SERVICES and enabled:
                disabled.discard("creative")
            if enabled:
                disabled.discard(service_id)
            else:
                disabled.add(service_id)
        self.cfg.disabled_services = sorted(disabled)
        try:
            save_config(self.cfg, self._config_path)
        except OSError as exc:
            _LOG.warning("service_toggle_save_failed err=%s", exc)
        if self._hud is not None:
            panel = self._hud.panels.get("integrations")
            if panel is not None and panel.tool is not None:
                panel.tool.load(self._integrations_payload())

    def _integrations_payload(self) -> str:
        mcp_children = []
        for name, raw in (self.cfg.mcp_servers or {}).items():
            if not isinstance(raw, dict):
                continue
            transport = "http" if raw.get("url") else "stdio"
            spec_ok = bool(raw.get("enabled", True)) and bool(raw.get("command") or raw.get("url"))
            en = self._is_service_enabled(f"mcp:{name}") and bool(raw.get("enabled", True))
            mcp_children.append({
                "id": f"mcp:{name}",
                "name": str(name),
                "active": spec_ok and en,
                "enabled": en,
                "detail": transport,
            })
        mcp_on = sum(1 for c in mcp_children if c["active"])

        task_children = [
            {
                "id": "tasks:notion",
                "name": "Notion",
                "active": bool(self.cfg.notion_token and self.cfg.notion_database_id) and self._is_service_enabled("tasks:notion"),
                "enabled": self._is_service_enabled("tasks:notion"),
                "detail": t("Bağlı") if (self.cfg.notion_token and self.cfg.notion_database_id) else t("Ayarlanmadı"),
            },
            {
                "id": "tasks:linear",
                "name": "Linear",
                "active": bool(self.cfg.linear_api_key) and self._is_service_enabled("tasks:linear"),
                "enabled": self._is_service_enabled("tasks:linear"),
                "detail": t("Bağlı") if self.cfg.linear_api_key else t("Ayarlanmadı"),
            },
            {
                "id": "tasks:todoist",
                "name": "Todoist",
                "active": bool(self.cfg.todoist_token) and self._is_service_enabled("tasks:todoist"),
                "enabled": self._is_service_enabled("tasks:todoist"),
                "detail": t("Bağlı") if self.cfg.todoist_token else t("Ayarlanmadı"),
            },
        ]
        tasks_on = sum(1 for c in task_children if c["active"])

        creative_children = [
            {
                "id": "blender",
                "name": "Blender",
                "active": self._is_service_enabled("blender"),
                "enabled": self._is_service_enabled("blender"),
                "detail": Path(self.cfg.blender_path).name if self.cfg.blender_path else t("Otomatik"),
            },
            {
                "id": "adobe",
                "name": "AE / Premiere",
                "active": self._is_service_enabled("adobe"),
                "enabled": self._is_service_enabled("adobe"),
                "detail": Path(self.cfg.aerender_path or self.cfg.premiere_path).name if (self.cfg.aerender_path or self.cfg.premiere_path) else t("Otomatik"),
            },
            {
                "id": "resolve",
                "name": "DaVinci Resolve",
                "active": self._is_service_enabled("resolve"),
                "enabled": self._is_service_enabled("resolve"),
                "detail": Path(self.cfg.resolve_path).name if self.cfg.resolve_path else t("Otomatik"),
            },
            {
                "id": "ytdlp",
                "name": "yt-dlp",
                "active": self._is_service_enabled("ytdlp"),
                "enabled": self._is_service_enabled("ytdlp"),
                "detail": "CLI",
            },
        ]
        creative_on = sum(1 for c in creative_children if c["active"])

        obs_en = self._is_service_enabled("obs")
        gh_en = self._is_service_enabled("github")
        gm_en = self._is_service_enabled("gmail")
        sp_en = self._is_service_enabled("spotify")
        dc_en = self._is_service_enabled("discord")
        ev_en = self._is_service_enabled("everything")
        pt_en = self._is_service_enabled("powertoys")
        cdp_en = self._is_service_enabled("cdp")
        services = [
            {
                "id": "mcp",
                "name": "MCP",
                "active": mcp_on > 0,
                "enabled": mcp_on > 0,
                "detail": f"{mcp_on}/{len(mcp_children)}" if mcp_children else "0",
                "expandable": True,
                "empty_hint": t("Ayarlar › MCP & Araçlar'dan MCP sunucusu ekle."),
                "children": mcp_children,
            },
            {"id": "obs", "name": "OBS Studio", "active": bool(self.cfg.obs_host) and obs_en, "enabled": obs_en, "detail": f":{self.cfg.obs_port}"},
            {
                "id": "creative",
                "name": t("Kreatif"),
                "active": creative_on > 0,
                "enabled": creative_on > 0,
                "detail": f"{creative_on}/{len(creative_children)}",
                "expandable": True,
                "children": creative_children,
            },
            {"id": "github", "name": "GitHub", "active": bool(self.cfg.github_repo or self.cfg.github_token) and gh_en, "enabled": gh_en, "detail": self.cfg.github_repo[:14]},
            {"id": "gmail", "name": "Gmail", "active": (self.gmail.connected if hasattr(self, "gmail") else False) and gm_en, "enabled": gm_en, "detail": ""},
            {"id": "spotify", "name": "Spotify", "active": (self.spotify.connected if hasattr(self, "spotify") else False) and sp_en, "enabled": sp_en, "detail": ""},
            {"id": "discord", "name": "Discord", "active": bool(self.cfg.discord_webhook) and dc_en, "enabled": dc_en, "detail": ""},
            {
                "id": "tasks",
                "name": t("Görevler"),
                "active": tasks_on > 0,
                "enabled": tasks_on > 0,
                "detail": f"{tasks_on}/{len(task_children)}",
                "expandable": True,
                "children": task_children,
            },
            {"id": "everything", "name": "Everything", "active": (bool(self.everything.available()) if hasattr(self, "everything") else False) and ev_en, "enabled": ev_en, "detail": ""},
            {"id": "powertoys", "name": "PowerToys Run", "active": pt_en and hasattr(self, "powertoys") and self.powertoys.available(), "enabled": pt_en, "detail": ""},
            {"id": "cdp", "name": "Browser CDP", "active": bool(self.cfg.cdp_port) and cdp_en, "enabled": cdp_en, "detail": f":{self.cfg.cdp_port}"},
        ]
        return json.dumps({"services": services}, ensure_ascii=False)

    def _show_marks(self, marks: list) -> None:
        if self._overlay is not None:
            self._overlay.set_marks(marks)

    def _attach_brain_tools(self, brain) -> None:
        if isinstance(brain, AnthropicBrain):
            brain.tool_runner = self._brain_tool
            brain.stop_check = lambda: self.control.cancelled or self.inbox.stopped
            brain.tool_scope = self.control.holding
            brain.inbox = self.inbox

    def _persona(self) -> str:
        orchestrator = getattr(self, "orchestrator", None)
        return orchestrator.persona if orchestrator is not None else "kitt"

    def _on_control_change(self, active: bool, persona: str) -> None:
        if not active and self.own_input is not None:
            self.own_input.release()
        if self._overlay is not None:
            if active:
                self._overlay.headroom = DOCK_HEADROOM if self._orb is not None and self._orb.isVisible() else 0
            self._overlay.set_state(active, persona)
        if self._orb is not None:
            self._orb.set_docked(active, STOPPED_MS if self.control.cancelled else LINGER_MS)
        self._sync_esc()

    def _sync_pointer_status(self) -> None:
        if self._overlay is not None:
            activity = self.control.activity
            self._overlay.set_status(pointer_status(activity, self.bus.current_state), is_pointer_action(activity))

    def _sync_waiting(self) -> None:
        if self._overlay is not None:
            self._overlay.set_waiting(self.assistant.confirm.remaining())

    def _on_control_step(self, text: str) -> None:
        if self._overlay is not None:
            self._overlay.set_step(text)

    def _on_control_cancel(self) -> None:
        _LOG.info("control_cancelled_by_escape")
        self.assistant.confirm.clear()
        if self._overlay is not None:
            self._overlay.show_stopped()

    def _capture_guard(self, hidden: bool) -> None:
        overlay = self._overlay
        if overlay is None or self._gui is None or overlay.excluded:
            return
        done = threading.Event()
        changed = [False]

        def apply() -> None:
            if overlay.isVisible():
                opacity = 0.0 if hidden else 1.0
                overlay.setWindowOpacity(opacity)
                for pane in getattr(overlay, "_extras", ()):
                    pane.setWindowOpacity(opacity)
                changed[0] = True
            done.set()

        self._gui.call.emit(apply)
        done.wait(0.5)
        if hidden and changed[0]:
            time.sleep(0.08)

    async def _brain_tool(self, name: str, data: dict) -> object:
        if name == "run_action":
            action, arg = str(data.get("action", "")).strip().lower(), str(data.get("arg", ""))
            before = (self.assistant.confirm.serial, self.calendar_actions.serial)
            if self.control.active:
                self.control.set_step(step_label(action, arg))
            ok, detail = await self._run_system_action(action, arg)
            detail = redact(detail)
            if ok and detail and (self.assistant.confirm.serial, self.calendar_actions.serial) != before:
                return CONFIRM_PREFIX + detail
            return ("ok: " if ok else "failed: ") + (detail or "-")
        if name == "list_windows":
            return redact((await self.assistant.execute("window_list", ""))[1])
        if name == "look_screen":
            with self.control.doing(name):
                raw = await self.screen_control.snapshot()
            if raw is None:
                return "denied: the user did not allow a screenshot"
            data64 = base64.b64encode(raw).decode("ascii")
            media = "image/png" if raw[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
            return [{"type": "image", "source": {"type": "base64", "media_type": media, "data": data64}}]
        return f"unknown tool {name}"

    async def _ask_screen_consent(self) -> str:
        if self._gui is None:
            return "no"
        loop = asyncio.get_running_loop()
        future: asyncio.Future[str] = loop.create_future()

        def answer(value: str) -> None:
            loop.call_soon_threadsafe(lambda: future.done() or future.set_result(value))

        def show() -> None:
            self._consent_box = ask_screen_consent(answer)

        self._gui.call.emit(show)
        with self.control.doing("approval"):
            try:
                return await asyncio.wait_for(future, timeout=35.0)
            except asyncio.TimeoutError:
                return "no"

    async def _look_at(self, path: Path, question: str) -> str:
        decision = await self.brain.decide(question, "", "", [], attachments=[str(path)])
        return decision.spoken_reply

    async def _proactive_loop(self) -> None:
        while True:
            try:
                await self._proactive_tick(datetime.now().astimezone())
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _LOG.warning("proactive_tick_failed err=%s", exc)
            await asyncio.sleep(20.0)

    async def _proactive_tick(self, now: datetime) -> None:
        lines = [t("Hatırlatma: {text}", text=text) for text in self.assistant.due_reminders()]
        if self.calendar.connected and self.meetings.lead > 0:
            if self.upcoming.stale(now + timedelta(minutes=self.meetings.lead + 1)):
                until = now + timedelta(minutes=self.meetings.lead + 30)
                self.upcoming.store(await asyncio.to_thread(self.calendar.list_events, now, until, 25), until)
            lines += self.meetings.due(self.upcoming.events, now)
        for line in lines:
            await self._notify(line)
        if self.cfg.morning_brief_enabled and parse_hhmm(self.cfg.morning_brief_time) and self.brief_clock.due(now):
            asyncio.create_task(self._morning_brief())

    async def _notify(self, text: str) -> None:
        if self.focus.active:
            self.focus.hold(text)
            return
        self._caption_reply(text)
        if self._tray is not None and self._gui is not None:
            self._gui.call.emit(lambda: self._tray.showMessage("K.I.T.T.", text))
        await self.telegram.send_proactive(text, voice=False)
        if self.cfg.discord_notify_jobs and self.cfg.discord_webhook and self._is_service_enabled("discord") and hasattr(self, "discord"):
            await asyncio.to_thread(self.discord.send_direct, text)
        if not self._recording:
            await self.tts.speak_desktop(text)

    def _sync_wake(self, cfg: KittConfig) -> None:
        if cfg.wake_word_enabled and self._wake is None:
            self._wake = WakeWordListener(
                transcribe=lambda p: self.stt.transcribe_file(p),
                on_wake=self._on_wake_word,
                is_paused=lambda: self._recording,
                is_speaking=lambda: self.tts.is_busy,
                echo=lambda: self.tts.recent_speech,
            )
            self._wake.start()
        elif not cfg.wake_word_enabled and self._wake is not None:
            self._wake.stop()
            self._wake = None
        if self._act_wake is not None and self._gui is not None:
            on = cfg.wake_word_enabled
            self._gui.call.emit(lambda: self._act_wake.setChecked(on))

    def _on_wake_word(self, persona: str, command: str = "") -> None:
        _LOG.info("wake_word persona=%s command=%s", persona, bool(command))
        with self._rec_lock:
            if self._recording:
                return
            if self.tts.is_busy:
                self.tts.stop_playback()
            if is_stop_command(command):
                if self.control.active:
                    self.control.cancel()
                return
            if command:
                self.bus.wake("mic")
                self.bus.set_state(KittState.THINKING, "wake")
                self._schedule(self._respond_desktop(command, None))
                return
            self._pending_attachments = []
            self._start_recording(hands_free=True)

    def _toggle_wake(self, on: bool) -> None:
        self.cfg.wake_word_enabled = bool(on)
        save_config(self.cfg, self._config_path)
        self._sync_wake(self.cfg)

    def _on_agent_notify(self, message: str, origin: str) -> None:
        tg_active = origin == "telegram" and self.telegram.is_session_active(600.0)
        if self.focus.active:
            self.focus.hold(message)
            if tg_active:
                self._tg_held.append(message)
            return
        if tg_active:
            self._schedule(self.telegram.send_proactive(message, voice=True))

    def _quip(self, line: str | None) -> str:
        return f" {line}" if line and self.cfg.quips_enabled else ""

    def _on_agent_spoken(self, text: str, ok: bool = True, origin: str = "desktop") -> None:
        if origin == "telegram" and self.telegram.is_session_active(600.0):
            return
        quip = self._quip(self.quips.on_agent_result(ok, self.orchestrator.persona))
        if self.focus.active or self._recording:
            return
        self._caption_reply(text + quip)
        self._schedule(self.tts.speak_desktop(text + quip))

    def _show_calendar(self, data: str) -> None:
        if self._hud is not None:
            self._hud.show("calendar", data)

    async def _confirm_calendar_delete(self, event_id: str) -> None:
        ok, msg = await self.calendar_actions.confirm_delete(event_id)
        if not ok and self._hud is not None:
            self._hud.show("result", msg)

    async def _open_app(self, arg: str) -> tuple[bool, str]:
        if self.own_input is not None and self.own_input.enabled():
            await asyncio.to_thread(self.own_input.expect_window, self._names_window(arg))
        ok, detail = await asyncio.to_thread(self.system.run, "open_app", arg)
        if ok:
            return ok, detail
        assistant = getattr(self, "assistant", None)
        if assistant is None:
            return False, detail
        found, more = await assistant.open_app(arg)
        return (True, "") if found else (False, more)

    async def _run_system_action(self, action: str, arg: str) -> tuple[bool, str]:
        assistant = getattr(self, "assistant", None)
        if assistant is not None and assistant.handles(action):
            return await assistant.run(action, arg)
        if action == "open_app":
            with self.control.doing(action):
                return await self._open_app(arg)
        if action in CALENDAR_ACTIONS:
            if self._hud is not None and action != "calendar_connect":
                self._hud.show("calendar", "")
            return await self.calendar_actions.run(action, arg)
        if action in ("silent_on", "silent_off"):
            self.set_silent(action == "silent_on")
            return True, ""
        if action == "focus_start":
            try:
                minutes = self.focus.start(float(arg or 25))
            except ValueError:
                return False, t("Takip süresini anlayamadım, dakika olarak söyle.")
            self._focus_planned = minutes
            if self._focus_timer is not None:
                self._focus_timer.cancel()
            loop = asyncio.get_running_loop()
            self._focus_timer = loop.call_later(minutes * 60.0, lambda: asyncio.ensure_future(self._end_focus()))
            await asyncio.to_thread(self.rgb.set_focus, True)
            return True, ""
        if action == "focus_stop":
            elapsed = self._focus_planned - self.focus.remaining() / 60.0
            planned = self._focus_planned
            report = await self._finish_focus()
            return True, report + self._quip(self.quips.on_focus_stop(planned, elapsed, self.orchestrator.persona))
        if action in ("pet_on", "pet_off", "pet_mode"):
            if action == "pet_mode":
                mode = norm_pet_mode(arg or "")
                if mode is None:
                    return False, t("Pet modunu anlayamadım. İkisi, kişiliğe göre, KITT ya da KARR diyebilirsin.")
                self._set_pet(enabled=True, mode=mode)
            else:
                self._set_pet(enabled=action == "pet_on")
            return True, ""
        if action == "party_start":
            parsed = resolve_party_color(arg or "")
            if parsed is not None:
                mode, hex_val = parsed
                self.cfg.party_rgb_mode = mode
                if hex_val:
                    self.cfg.party_rgb_hex = hex_val
                save_config(self.cfg, self._config_path)
                self.rgb.update_config(self.cfg)
            self.party.start()
            self.bus.set_mode("party", 1.0)
            return True, ""
        if action == "party_stop":
            await asyncio.to_thread(self.party.stop)
            self.bus.set_mode("party", 0.0)
            return True, ""
        if action in ("map_show", "image_open", "image_edit", "diff_show"):
            if self._hud is None:
                return False, fill(t("Panel ekranı hazır değil, @ad."))
            arg = (arg or "").strip()
            if action == "map_show":
                if not arg:
                    return False, fill(t("Hangi yeri göstereyim, @ad?"))
                self._hud.show("map", arg)
            elif action == "image_open":
                if not Path(arg.strip('"')).is_file():
                    return False, fill(t("O dosyayı bulamadım, @ad."))
                self._hud.show("image", arg.strip('"'))
            elif action == "diff_show":
                if arg and not Path(arg).is_dir():
                    return False, fill(t("O proje klasörünü bulamadım, @ad."))
                self._hud.show("diff", arg)
            else:
                op, _, value = arg.partition(" ")
                op = norm(op)
                if op not in IMAGE_OPS or (op == "crop" and norm(value) not in CROPS and len(value.replace(",", " ").split()) != 4):
                    return False, fill(t("Bu görüntü işlemini anlayamadım, @ad."))
                self._hud.request.emit("image_op", f"{op}|{norm(value) if op == 'crop' and norm(value) in CROPS else value}")
            return True, ""
        if action in ("panel_layout", "panel_move", "panel_size"):
            if self._hud is None:
                return False, fill(t("Panel ekranı hazır değil, @ad."))
            try:
                if action == "panel_layout":
                    preset = norm(arg or "")
                    if preset not in LAYOUTS:
                        raise ValueError(arg)
                    self._hud.request.emit("layout", preset)
                elif action == "panel_move":
                    kind, where = parse_target(arg or "", POSITIONS)
                    self._hud.request.emit("move", f"{kind}|{where}")
                else:
                    kind, size = parse_target(arg or "", SIZES)
                    self._hud.request.emit("size", f"{kind}|{size}")
            except ValueError:
                return False, fill(t("Bu yerleşimi anlayamadım, @ad."))
            return True, ""
        if action in ("timer_start", "timer_stop", "weather_show", "file_search", "note_show", "note_add"):
            if self._hud is None:
                return False, fill(t("Panel ekranı hazır değil, @ad."))
            arg = (arg or "").strip()
            if action in ("timer_start", "weather_show", "file_search", "note_add") and not arg:
                return False, fill(t("Bunun için biraz daha bilgi lazım, @ad."))
            if action == "timer_start":
                self._hud.show("timer", arg)
            elif action == "timer_stop":
                self._hud.show("timer", "stop")
            elif action == "weather_show":
                self._hud.show("weather", arg)
                try:
                    data = await asyncio.wait_for(asyncio.to_thread(fetch_weather, arg), timeout=8)
                    return True, weather_summary(data)
                except Exception as exc:
                    _LOG.warning("weather_fetch_failed err=%s", exc)
                    return True, ""
            elif action == "file_search":
                self._hud.show("files", arg)
            elif action == "note_show":
                self._hud.show("note", f"show|{arg}")
            else:
                self._hud.show("note", f"add|{arg}")
            return True, ""
        if action in ("panel_show", "panel_note", "panel_hide"):
            if self._hud is None:
                return False, fill(t("Panel ekranı hazır değil, @ad."))
            kind = (arg or "").strip().lower()
            if action == "panel_hide":
                target = ALIASES.get(norm(kind), norm(kind)) if kind else ""
                if target and target not in KINDS:
                    return False, t("O paneli tanımıyorum. Görevler, sistem, sonuç, terminal, medya ya da ağ diyebilirsin.")
                self._hud.hide(target)
            elif action == "panel_note":
                self._hud.show("result", arg or "")
            elif norm(kind) in KINDS or ALIASES.get(norm(kind)) in KINDS:
                target = ALIASES.get(norm(kind), norm(kind))
                if target == "integrations" and hasattr(self, "cfg"):
                    payload = await asyncio.to_thread(self._integrations_payload)
                    self._hud.show(target, payload)
                else:
                    self._hud.show(target)
                if target == "system":
                    return True, await asyncio.to_thread(system_summary)
            else:
                return False, t("O paneli tanımıyorum. Görevler, sistem, sonuç, terminal, medya ya da ağ diyebilirsin.")
            return True, ""
        if action == "turbo_boost":
            self.bus.set_mode("turbo", 1.0)
            self.bus.set_mode("turbo", 0.0)
            if not self._recording:
                asyncio.create_task(self.tts.play_turbo())
            return True, ""
        try:
            return await asyncio.to_thread(self.system.run, action, arg)
        except Exception as exc:
            _LOG.warning("system_action_failed action=%s err=%s", action, exc)
            return False, fill(t("Komut çalışmadı, @ad."))

    async def _finish_focus(self) -> str:
        if self._focus_timer is not None:
            self._focus_timer.cancel()
            self._focus_timer = None
        report, _held = self.focus.stop()
        tg_held, self._tg_held = self._tg_held, []
        await asyncio.to_thread(self.rgb.set_focus, False)
        if tg_held and self.telegram.is_session_active(600.0):
            await self.telegram.send_proactive(t("Takip sırasında gelenler:\n") + "\n\n".join(tg_held), voice=False)
        return report

    async def _end_focus(self) -> None:
        self._focus_timer = None
        report = await self._finish_focus()
        if not self._recording:
            await self.tts.speak_desktop(report)

    def _brief_state_path(self) -> Path:
        return (self._config_path or default_config_path()).parent / "state.json"

    def _claim_brief_today(self) -> bool:
        path = self._brief_state_path()
        try:
            state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, json.JSONDecodeError):
            state = {}
        today = date.today().isoformat()
        if state.get("last_brief") == today:
            return False
        state["last_brief"] = today
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
        return True

    async def _morning_brief(self) -> None:
        try:
            resp = await self.orchestrator.handle_input(t(_BRIEF_PROMPT), origin="brief")
        except Exception as exc:
            _LOG.warning("brief_failed err=%s", exc)
            return
        if not resp.spoken_text:
            return
        await self.telegram.send_proactive(resp.spoken_text, voice=False)
        if not self._recording:
            self._caption_reply(resp.spoken_text)
            await self.tts.speak_desktop(resp.spoken_text)

    def _on_approval_request(self, req_id: str, summary: str) -> None:
        self._schedule(self.telegram.send_approval_request(req_id, summary))

    def _on_hotkey_trigger(self) -> None:
        with self._rec_lock:
            if not self._recording:
                self._pending_attachments = []
                self._start_recording()
                return
        self._finish_recording()

    def _on_screen_hotkey(self) -> None:
        with self._rec_lock:
            if not self._recording:
                try:
                    self._pending_attachments = [str(capture_screen())]
                except Exception as exc:
                    _LOG.warning("screen_capture_failed err=%s", exc)
                    self._pending_attachments = []
                self._start_recording()
                return
        self._finish_recording()

    def _start_recording(self, hands_free: bool = False) -> None:
        if self.tts.is_busy:
            self.tts.stop_playback()
        self._recorder.silence_s = WAKE_SILENCE_S if hands_free else SILENCE_STOP_S
        self._schedule(asyncio.to_thread(self.active_window.refresh))
        self._recording = True
        self.bus.wake("mic")
        self.bus.set_state(KittState.LISTENING, "mic")
        self._recorder.start()
        self._schedule(self.brain.warm_up())
        self._schedule(self.tts.warm_up())
        self._schedule(asyncio.to_thread(self.stt.warm_up))

    def _finish_recording(self) -> None:
        with self._rec_lock:
            if not self._recording:
                return
            self._recording = False
            wav_path = self._recorder.stop()
            attachments, self._pending_attachments = self._pending_attachments, []
        if wav_path is None and not attachments:
            self.bus.set_state(KittState.IDLE, "")
            if getattr(self._recorder, "silent", False):
                self._schedule(self._mic_silent_notice())
            return
        self.bus.set_state(KittState.THINKING, "stt")
        self._schedule(self._handle_desktop_wav(wav_path, attachments))


    async def _handle_desktop_wav(self, wav_path: Path | None, attachments: list[str] | None = None) -> None:
        transcript = ""
        if wav_path is not None:
            try:
                transcript = await asyncio.to_thread(self.stt.transcribe_file, wav_path)
            except Exception as exc:
                self.bus.set_state(KittState.ERROR, str(exc))
                return
            finally:
                if wav_path.exists():
                    try:
                        wav_path.unlink()
                    except OSError:
                        pass
        if not transcript and attachments:
            transcript = t(_SCREEN_PROMPT)
        if not transcript:
            self.bus.set_state(KittState.IDLE, "")
            return
        await self._respond_desktop(transcript, attachments)

    async def _respond_desktop(self, transcript: str, attachments: list[str] | None) -> None:
        if self._caption is not None:
            self._caption.user(transcript)
        quip = self._quip(self.quips.on_user_input(datetime.now(), self.orchestrator.persona))
        feed = SpeechFeed()
        speaker: list[asyncio.Task] = []

        def on_speech(sentence: str) -> None:
            if self._recording or feed.closed:
                return
            if not speaker:
                self.tts.stop_playback()
                speaker.append(asyncio.ensure_future(self.tts.speak_stream(feed)))
            if feed.push(sentence):
                self._caption_reply(feed.text)

        ack_task = asyncio.create_task(self.tts.play_ack())
        resp_task = asyncio.create_task(
            self.orchestrator.handle_input(
                transcript, origin="desktop", attachments=attachments, on_speech=on_speech
            )
        )
        cue_task = asyncio.create_task(self._waiting_cues(resp_task, ack_task, lambda: not feed.started))
        try:
            resp = await resp_task
            await self._end_cues(ack_task, cue_task, stop=not speaker)
            final = (resp.spoken_text + quip).strip()
            if final:
                self._caption_reply(final)
            rest = unspoken(final, feed.text) if speaker else final
            if speaker and rest is None:
                feed.close()
                await speaker[0]
                rest = final
            if rest and not self._recording:
                if speaker and not feed.closed:
                    feed.push(rest)
                else:
                    await self.tts.speak_desktop(rest)
        except Exception as exc:
            for task in (ack_task, cue_task):
                if not task.done():
                    task.cancel()
            self.bus.set_state(KittState.ERROR, str(exc))
        finally:
            feed.close()
            if speaker:
                await asyncio.gather(speaker[0], return_exceptions=True)

    async def _end_cues(self, ack_task: asyncio.Task, cue_task: asyncio.Task, stop: bool = True) -> None:
        if stop and (not ack_task.done() or self._cue_active):
            self.tts.stop_playback()
        for task in (ack_task, cue_task):
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                _LOG.warning("cue_failed err=%s", exc)

    async def _waiting_cues(
        self, work: asyncio.Task, ack_task: asyncio.Task, quiet: Callable[[], bool] = lambda: True
    ) -> int:
        try:
            await ack_task
        except Exception:
            pass

        async def play(index: int) -> None:
            phrase = self.tts.wait_phrase(index)
            if phrase:
                self._caption_reply(phrase)
            self._cue_active = True
            try:
                await self.tts.play_wait(index, phrase)
            finally:
                self._cue_active = False

        return await waiting_cues(work, play, allowed=lambda: not self._recording and quiet())

    async def _idle_watch(self) -> None:
        while not self._stop_bg.is_set():
            await asyncio.sleep(3.0)
            if not self._recording:
                await asyncio.to_thread(self.active_window.refresh)
            scanning = self.bus.mode("scan") >= 0.5
            minutes = float(self.cfg.scanner_idle_minutes)
            try:
                idle = idle_seconds()
            except Exception:
                return
            calm = (
                self.bus.current_state == KittState.IDLE
                and not self.tts.is_busy
                and not self._recording
                and self.bus.mode("party") < 0.5
            )
            if not scanning and minutes > 0 and idle >= minutes * 60.0 and calm:
                self.bus.set_mode("scan", 1.0)
            elif scanning and (idle < 3.0 or not calm):
                self.bus.set_mode("scan", 0.0)

    async def _vram_janitor(self) -> None:
        ticks = 0
        while not self._stop_bg.is_set():
            await asyncio.sleep(10.0)
            ticks += 1
            if self.cfg.openrgb_enabled and not self.rgb.is_connected:
                try:
                    ok = await asyncio.to_thread(self.rgb.connect)
                    if ok:
                        _LOG.info("openrgb_reconnected")
                except Exception:
                    pass
            if ticks % 6 == 0:
                keep = float(self.cfg.tts_keep_loaded_minutes)
                if keep > 0:
                    self.tts.release_vram_if_idle(keep * 60.0)

    def _bg_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop

        async def _boot() -> None:
            if self.cfg.openrgb_enabled:
                try:
                    ok = await asyncio.to_thread(self.rgb.connect)
                    _LOG.info("openrgb_connect ok=%s", ok)
                except Exception as exc:
                    _LOG.warning("openrgb_connect err=%s", exc)
            if self.cfg.telegram_token and int(self.cfg.allowed_user_id) > 0:
                try:
                    await self.telegram.start()
                except Exception as exc:
                    _LOG.exception("telegram_boot_failed err=%s", exc)
            self._vram_task = asyncio.create_task(self._vram_janitor())
            self._idle_task = asyncio.create_task(self._idle_watch())
            asyncio.create_task(self.brain.warm_up())
            if self.cfg.morning_brief_enabled and not parse_hhmm(self.cfg.morning_brief_time) and self._claim_brief_today():
                asyncio.create_task(self._morning_brief())
            self._proactive_task = asyncio.create_task(self._proactive_loop())

        loop.run_until_complete(_boot())
        self._bg_ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(asyncio.wait_for(self.agents.cancel_all(), 8.0))
            except Exception:
                pass
            if hasattr(self, "jobs"):
                for task in list(self.jobs._tasks.values()):
                    task.cancel()
            try:
                loop.run_until_complete(asyncio.wait_for(self.brain.close(), 3.0))
            except Exception:
                pass
            if self._vram_task is not None:
                self._vram_task.cancel()
            if self._idle_task is not None:
                self._idle_task.cancel()
            if self._proactive_task is not None:
                self._proactive_task.cancel()
            self.party.stop()
            try:
                loop.run_until_complete(self.telegram.stop())
            except Exception:
                pass
            loop.close()

    def start_background(self) -> None:
        self._bg_ready.clear()
        self._stop_bg.clear()
        self._bg_thread = threading.Thread(target=self._bg_main, daemon=True)
        self._bg_thread.start()
        self._bg_ready.wait(timeout=5.0)
        if self._register_hotkey:
            try:
                self._hotkey = HotkeyListener(self.cfg.hotkey, self._on_hotkey_trigger)
                self._hotkey.start()
            except Exception:
                self._hotkey = None
            self._register_screen_hotkey(self.cfg.screen_hotkey)

    def _register_screen_hotkey(self, spec: str) -> None:
        if self._screen_hotkey is not None:
            self._screen_hotkey.stop()
            self._screen_hotkey = None
        try:
            self._screen_hotkey = HotkeyListener(spec, self._on_screen_hotkey, hotkey_id=2)
            self._screen_hotkey.start()
        except Exception as exc:
            _LOG.warning("screen_hotkey_failed err=%s", exc)
            self._screen_hotkey = None

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.cfg, on_saved=self._on_settings_saved)
        dlg.exec()

    def _on_settings_saved(self, updated: KittConfig) -> None:
        prev = self.cfg
        updated = replace(updated, routines=dict(self.assistant.routines))
        self.cfg = updated
        set_language(updated.language)
        set_user_name(updated.user_name)
        save_config(updated, self._config_path)
        self._schedule(self.brain.close())
        self.brain = create_brain(updated)
        self._attach_brain_tools(self.brain)
        self.stt.set_engine(updated.stt_engine)
        self.obsidian.update_vault(updated.obsidian_vault_path)
        self.vault_search.update_vault(updated.obsidian_vault_path)
        self.home.update(updated.ha_url, updated.ha_token)
        self.meetings.lead = int(updated.meeting_reminder_minutes)
        self.brief_clock.at = updated.morning_brief_time
        self._sync_wake(updated)
        self.memory.update_vault(updated.obsidian_vault_path)
        self.system.update_shortcuts(updated.app_shortcuts)
        self.agents.update_config(updated)
        self.orchestrator.update_config(updated, self.brain)
        self.tts.update_config(updated)
        self.rgb.update_config(updated)
        if updated.openrgb_enabled and not self.rgb.is_connected:
            self._schedule(asyncio.to_thread(self.rgb.connect))
        self.telegram.update_config(updated)
        if (
            updated.telegram_token != prev.telegram_token
            or int(updated.allowed_user_id) != int(prev.allowed_user_id)
        ):
            async def _restart_tg() -> None:
                try:
                    await self.telegram.stop()
                    await self.telegram.start()
                except Exception as exc:
                    _LOG.exception("telegram_restart_failed err=%s", exc)

            self._schedule(_restart_tg())
        if self._register_hotkey and updated.hotkey != prev.hotkey:
            if self._hotkey is not None:
                self._hotkey.stop()
            try:
                self._hotkey = HotkeyListener(updated.hotkey, self._on_hotkey_trigger)
                self._hotkey.start()
            except Exception:
                self._hotkey = None
        if self._register_hotkey and updated.screen_hotkey != prev.screen_hotkey:
            self._register_screen_hotkey(updated.screen_hotkey)
        if self._act_silent is not None and self._act_silent.isChecked() != updated.silent_mode:
            self._act_silent.setChecked(updated.silent_mode)
        if self._orb is not None:
            self._orb.set_always_on_top(updated.orb_always_on_top)
            self._orb.set_scale(updated.orb_scale)
            if updated.orb_visible:
                self._orb.show()
            else:
                self._orb.hide()
        self._sync_pet(updated)
        if self._caption is not None:
            self._caption.set_enabled(updated.captions_enabled or updated.silent_mode)
        if updated.silent_mode:
            self.tts.stop_playback()
        if self._hud is not None:
            self._hud.vault = updated.obsidian_vault_path
        if (updated.google_client_path, updated.google_calendar_id) != (prev.google_client_path, prev.google_calendar_id):
            self.calendar = GoogleCalendar(updated.google_client_path, updated.google_calendar_id)
            self.calendar_actions.update(self.calendar)

    def _sync_pet(self, cfg: KittConfig) -> None:
        if cfg.pet_enabled and self._pet is None:
            try:
                self._pet = PetWindow(self.bus, load_sprites(SPRITES_PATH))
            except (OSError, ValueError, KeyError) as exc:
                _LOG.warning("pet_load_failed err=%s", exc)
                return
        if self._pet is not None:
            self._pet.screen_name = cfg.pet_screen
            self._pet.configure(cfg.pet_mode, float(cfg.pet_scale), float(cfg.pet_speed), cfg.pet_fights)
            self._pet.on_command = lambda action, arg: self._set_pet(enabled=action != "pet_off", mode=arg or None)
            self._pet.on_screen = self._save_pet_screen
            self._pet.setVisible(cfg.pet_enabled)

    def _save_pet_screen(self, name: str) -> None:
        self.cfg.pet_screen = name
        save_config(self.cfg, self._config_path)

    def _set_pet(self, enabled: bool | None = None, mode: str | None = None) -> None:
        if enabled is not None:
            self.cfg.pet_enabled = enabled
        if mode is not None:
            self.cfg.pet_mode = mode
        save_config(self.cfg, self._config_path)
        if self._gui is not None:
            self._gui.call.emit(lambda: self._sync_pet(self.cfg))

    async def _mic_silent_notice(self) -> None:
        _LOG.warning("mic_silent")
        text = fill(t("Mikrofondan ses gelmiyor, @ad. Windows'ta sessize alınmış ya da seviyesi kısık olabilir."))
        self._caption_reply(text)
        await self.tts.speak_desktop(text)

    def _on_timer_done(self, label: str) -> None:
        text = fill(t("Süre doldu: {label}, @ad.", label=label)) if label else fill(t("Süre doldu, @ad."))
        self._caption_reply(text)
        if not self._recording:
            self._schedule(self.tts.speak_desktop(text))

    def _caption_reply(self, text: str) -> None:
        if self._caption is not None:
            self._caption.reply(text)

    def _toggle_captions(self) -> None:
        self.cfg.captions_enabled = not self.cfg.captions_enabled
        save_config(self.cfg, self._config_path)
        if self._caption is not None:
            self._caption.set_enabled(self.cfg.captions_enabled or self.cfg.silent_mode)

    def set_silent(self, on: bool) -> None:
        on = bool(on)
        self.cfg.silent_mode = on
        self.tts.silent = on
        save_config(self.cfg, self._config_path)
        if on and self.tts.is_busy:
            self.tts.stop_playback()
        _LOG.info("silent_mode on=%s", on)

        def _ui() -> None:
            if self._caption is not None:
                self._caption.set_enabled(self.cfg.captions_enabled or on)
                self._caption.reply(t("Sessiz mod açık, yazıyla yanıt veriyorum.") if on else t("Sessiz mod kapalı."))
            if self._act_silent is not None and self._act_silent.isChecked() != on:
                self._act_silent.setChecked(on)

        if self._gui is not None:
            self._gui.call.emit(_ui)
        else:
            _ui()

    def _toggle_silent(self) -> None:
        self.set_silent(not self.cfg.silent_mode)

    def _toggle_pet(self) -> None:
        self.cfg.pet_enabled = not self.cfg.pet_enabled
        save_config(self.cfg, self._config_path)
        self._sync_pet(self.cfg)

    def _on_files_dropped(self, paths: list[str]) -> None:
        added = self.orchestrator.attach_files(paths)
        if not added:
            return
        names = ", ".join(Path(p).name for p in added[:3])
        if len(added) > 3:
            names += f" (+{len(added) - 3})"
        _LOG.info("orb_files_attached count=%d total=%d", len(added), len(self.orchestrator.context_files()))
        self.bus.wake("drop")
        total = len(self.orchestrator.context_files())
        if self._tray is not None:
            self._tray.setToolTip(t("K.I.T.T. ({total} bağlam dosyası)", total=total))
            self._tray.showMessage("K.I.T.T.", t("Konuşma bağlamına eklendi: {names}", names=names))

    def _on_clear_context(self) -> None:
        self.orchestrator.clear_context_files()
        if self._tray is not None:
            self._tray.setToolTip("K.I.T.T.")
            self._tray.showMessage("K.I.T.T.", t("Bağlam dosyaları temizlendi."))

    def _toggle_orb(self) -> None:
        if self._orb is None:
            return
        if self._orb.isVisible():
            self._orb.hide()
        else:
            self._orb.show()

    def run(self) -> int:
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AllastorV.KITT.AIAgent")
        qt_app = QApplication.instance() or QApplication(sys.argv)
        qt_app.setQuitOnLastWindowClosed(False)
        if APP_ICON.is_file():
            qt_app.setWindowIcon(QIcon(str(APP_ICON)))
        self._orb = OrbWindow(
            self.cfg,
            self.bus,
            on_open_settings=self.open_settings,
            on_quit=self.shutdown,
            on_files_dropped=self._on_files_dropped,
            context_files_provider=self.orchestrator.context_files,
            on_clear_context=self._on_clear_context,
            silent_provider=lambda: self.cfg.silent_mode,
            on_toggle_silent=self.set_silent,
        )
        if self.cfg.orb_visible:
            self._orb.show()
        self._gui = _GuiCall()
        self._sync_pet(self.cfg)
        self._hud = HudManager(self.bus, lambda: [*self.agents.list_tasks(), *self.jobs.records()])
        self._hud.vault = self.cfg.obsidian_vault_path
        self._hud.on_timer_done = self._on_timer_done
        self._hud.on_calendar_delete = lambda event_id: self._schedule(self._confirm_calendar_delete(event_id))
        self._hud.on_service_toggle = self._on_service_toggle
        self._caption = CaptionBar(self.bus)
        self._overlay = ControlOverlay()
        self._orb.dock_moved.connect(self._overlay.follow_dock)
        self._caption.set_enabled(self.cfg.captions_enabled or self.cfg.silent_mode)
        self.bus.set_state(KittState.BOOT, "startup")
        QTimer.singleShot(1800, lambda: self.bus.set_state(KittState.IDLE, ""))

        tray = QSystemTrayIcon(QIcon(str(APP_ICON)) if APP_ICON.is_file() else _build_tray_icon(), qt_app)
        tray.setToolTip("K.I.T.T.")
        menu = QMenu()
        act_orb = QAction(t("Orb Göster / Gizle"), menu)
        act_pet = QAction(t("Pet Aç / Kapat"), menu)
        act_pet.triggered.connect(self._toggle_pet)
        act_cap = QAction(t("Konuşma Yazısı Aç / Kapat"), menu)
        act_cap.triggered.connect(self._toggle_captions)
        act_silent = QAction(t("Sessiz Mod"), menu)
        act_silent.setCheckable(True)
        act_silent.setChecked(self.cfg.silent_mode)
        act_silent.triggered.connect(self.set_silent)
        self._act_silent = act_silent
        act_wake = QAction(t("Uyandırma Kelimesi (KITT)"), menu)
        act_wake.setCheckable(True)
        act_wake.setChecked(self.cfg.wake_word_enabled)
        act_wake.triggered.connect(self._toggle_wake)
        self._act_wake = act_wake
        act_set = QAction(t("Ayarlar"), menu)
        act_quit = QAction(t("Çıkış"), menu)
        act_orb.triggered.connect(self._toggle_orb)
        act_set.triggered.connect(self.open_settings)
        act_quit.triggered.connect(self.shutdown)
        menu.addAction(act_orb)
        menu.addAction(act_pet)
        menu.addAction(act_cap)
        menu.addAction(act_silent)
        menu.addAction(act_wake)
        menu.addAction(act_set)
        menu.addSeparator()
        menu.addAction(act_quit)
        tray.setContextMenu(menu)
        tray.show()
        self._tray = tray

        self.start_background()
        self._sync_wake(self.cfg)
        try:
            return int(qt_app.exec())
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._stop_bg.set()
        if self._hotkey is not None:
            self._hotkey.stop()
            self._hotkey = None
        if self._screen_hotkey is not None:
            self._screen_hotkey.stop()
            self._screen_hotkey = None
        if self._wake is not None:
            self._wake.stop()
            self._wake = None
        self._esc.close()
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._bg_thread is not None and self._bg_thread.is_alive():
            self._bg_thread.join(timeout=15.0)
        self.rgb.close()
        self.stt.close()
        if self._orb is not None:
            self._orb.close()
        if self._pet is not None:
            self._pet.close()
        if self._hud is not None:
            self._hud.close()
        if self._caption is not None:
            self._caption.close()
        if self._overlay is not None:
            self._overlay.close()
        if self._tray is not None:
            self._tray.hide()
        qt_app = QApplication.instance()
        if qt_app is not None:
            qt_app.quit()


class _GuiCall(QObject):
    call = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self.call.connect(lambda fn: fn())


def norm_pet_mode(text: str) -> str | None:
    t = text.strip().lower().translate(str.maketrans("çğıöşü", "cgiosu"))
    if not t:
        return None
    if "iki" in t or "hep" in t or "both" in t:
        return "ikisi"
    if "kisili" in t or "persona" in t or "mod" in t:
        return "persona"
    if "karr" in t:
        return "karr"
    if "kitt" in t:
        return "kitt"
    return t if t in PET_MODES else None


def main() -> int:
    _setup_logging()
    return KittApplication().run()


if __name__ == "__main__":
    raise SystemExit(main())
