from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from kitt.core.secret_store import is_protected, protect, protect_fields, register_secrets, unprotect, unprotect_fields

_SAVE_LOCK = threading.Lock()

SECRET_FIELDS = (
    "telegram_token",
    "ha_token",
    "obs_password",
    "github_token",
    "spotify_client_secret",
    "discord_webhook",
    "notion_token",
    "linear_api_key",
    "todoist_token",
)


def default_config_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "KITT" / "config.json"
    return Path.home() / ".kitt" / "config.json"


@dataclass
class KittConfig:
    language: str = "en"
    user_name: str = ""
    telegram_token: str = ""
    allowed_user_id: int = 0
    manager_brain: str = "antigravity"
    antigravity_model: str = "gemini-4-neon-medium"
    brain_persistent: bool = True
    brain_history_turns: int = 6
    claude_model: str = ""
    api_model: str = "claude-haiku-5-5"
    api_effort: str = "low"
    ollama_keep_alive: str = "30m"
    stt_engine: str = "auto"
    tts_keep_loaded_minutes: float = 20.0
    silent_mode: bool = False
    enabled_agents: dict[str, bool] = field(
        default_factory=lambda: {"antigravity": True, "claude": True, "codex": False}
    )
    agent_priority: list[str] = field(
        default_factory=lambda: ["antigravity", "claude", "codex"]
    )
    max_concurrent_agents: int = 2
    watchdog_seconds: float = 300.0
    hotkey: str = "ctrl+alt+k"
    screen_hotkey: str = "ctrl+alt+s"
    morning_brief_enabled: bool = True
    morning_brief_time: str = "08:30"
    meeting_reminder_minutes: int = 10
    wake_word_enabled: bool = False
    api_tools: bool = False
    control_approval: str = "important"
    own_pointer: bool = True
    ha_url: str = ""
    ha_token: str = ""
    routines: dict[str, list[list[str]]] = field(default_factory=dict)
    scanner_idle_minutes: float = 10.0
    quips_enabled: bool = True
    captions_enabled: bool = True
    pet_enabled: bool = True
    pet_mode: str = "ikisi"
    pet_scale: float = 1.0
    pet_screen: str = ""
    pet_speed: float = 1.0
    pet_fights: str = "normal"
    focus_rgb_hex: str = "#D41E28"
    app_shortcuts: dict[str, str] = field(
        default_factory=lambda: {
            "not defteri": "notepad.exe",
            "hesap makinesi": "calc.exe",
            "dosya gezgini": "explorer.exe",
            "görev yöneticisi": "taskmgr.exe",
            "notepad": "notepad.exe",
            "calculator": "calc.exe",
            "file explorer": "explorer.exe",
            "task manager": "taskmgr.exe",
        }
    )
    voice_ref_path: str = ""
    voice_fx_enabled: bool = True
    telegram_voice_enabled: bool = True
    obsidian_vault_path: str = ""
    openrgb_enabled: bool = True
    openrgb_host: str = "127.0.0.1"
    openrgb_port: int = 6742
    idle_rgb_mode: str = "restore"
    idle_rgb_hex: str = "#6E1418"
    party_rgb_mode: str = "cycle"
    party_rgb_hex: str = "#D41E28"
    party_rgb_min_brightness: int = 10
    party_rgb_max_brightness: int = 100
    orb_visible: bool = True
    orb_always_on_top: bool = True
    orb_scale: float = 1.0
    agy_path: str = str(Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe")
    claude_path: str = "claude"
    codex_path: str = "codex"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    google_client_path: str = ""
    google_calendar_id: str = "primary"
    mcp_servers: dict[str, dict[str, object]] = field(default_factory=dict)
    obs_host: str = "127.0.0.1"
    obs_port: int = 4455
    obs_password: str = ""
    blender_path: str = ""
    aerender_path: str = ""
    premiere_path: str = ""
    resolve_path: str = ""
    github_repo: str = ""
    github_token: str = ""
    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    discord_webhook: str = ""
    discord_notify_jobs: bool = False
    notion_token: str = ""
    notion_database_id: str = ""
    linear_api_key: str = ""
    linear_team_id: str = ""
    todoist_token: str = ""
    everything_enabled: bool = True
    everything_path: str = ""
    powertoys_enabled: bool = True
    cdp_port: int = 9222
    disabled_services: list[str] = field(default_factory=list)


def _protect_mcp(servers: object) -> dict[str, dict[str, object]]:
    if not isinstance(servers, dict):
        return {}
    out: dict[str, dict[str, object]] = {}
    for name, entry in servers.items():
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        for bag in ("env", "headers"):
            if isinstance(item.get(bag), dict):
                item[bag] = {k: protect(v) if isinstance(v, str) and v else v for k, v in item[bag].items()}
        out[str(name)] = item
    return out


def _unprotect_mcp(servers: object) -> tuple[dict[str, dict[str, object]], bool]:
    if not isinstance(servers, dict):
        return {}, False
    out: dict[str, dict[str, object]] = {}
    had_plain = False
    for name, entry in servers.items():
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        for bag in ("env", "headers"):
            if isinstance(item.get(bag), dict):
                clean = {}
                for k, v in item[bag].items():
                    if isinstance(v, str) and v:
                        if not is_protected(v):
                            had_plain = True
                        clean[k] = unprotect(v)
                    else:
                        clean[k] = v
                item[bag] = clean
        out[str(name)] = item
    return out, had_plain


def collect_secrets(cfg: KittConfig) -> list[str]:
    values: list[str] = []
    for key in SECRET_FIELDS:
        val = getattr(cfg, key, "")
        if isinstance(val, str) and val:
            values.append(val)
    if isinstance(cfg.mcp_servers, dict):
        for entry in cfg.mcp_servers.values():
            if not isinstance(entry, dict):
                continue
            for bag in ("env", "headers"):
                if isinstance(entry.get(bag), dict):
                    for v in entry[bag].values():
                        if isinstance(v, str) and v:
                            values.append(v)
    return values


def load_config(path: Path | None = None) -> KittConfig:
    target = path or default_config_path()
    if not target.exists():
        cfg = KittConfig()
        register_secrets(collect_secrets(cfg))
        return cfg
    raw = json.loads(target.read_text(encoding="utf-8"))
    defaults = asdict(KittConfig())
    merged = {k: raw.get(k, v) for k, v in defaults.items()}
    had_corrupt = any(
        isinstance(merged.get(k), str) and is_protected(merged[k]) and not unprotect(merged[k])
        for k in SECRET_FIELDS
    )
    decrypted, had_plain = unprotect_fields(merged, SECRET_FIELDS)
    mcp_clean, mcp_plain = _unprotect_mcp(decrypted.get("mcp_servers"))
    decrypted["mcp_servers"] = mcp_clean
    cfg = KittConfig(**decrypted)
    register_secrets(collect_secrets(cfg))
    if (had_plain or mcp_plain) and not had_corrupt:
        try:
            save_config(cfg, target)
        except OSError:
            pass
    return cfg


def save_config(cfg: KittConfig, path: Path | None = None) -> None:
    target = path or default_config_path()
    register_secrets(collect_secrets(cfg))
    stored = protect_fields(asdict(cfg), SECRET_FIELDS)
    stored["mcp_servers"] = _protect_mcp(stored.get("mcp_servers"))
    payload = json.dumps(stored, indent=2, ensure_ascii=False)
    with _SAVE_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, target)


def redact_config(cfg: KittConfig) -> dict[str, object]:
    data = asdict(cfg)
    for key in SECRET_FIELDS:
        if data.get(key):
            data[key] = "***"
    servers = data.get("mcp_servers")
    if isinstance(servers, dict):
        redacted_servers = {}
        for name, entry in servers.items():
            if not isinstance(entry, dict):
                continue
            item = dict(entry)
            for bag in ("env", "headers"):
                if isinstance(item.get(bag), dict):
                    item[bag] = {k: "***" if v else "" for k, v in item[bag].items()}
            redacted_servers[name] = item
        data["mcp_servers"] = redacted_servers
    return data
