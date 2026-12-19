from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from kitt.core.secret_store import protect_fields, unprotect_fields

SECRET_FIELDS = ("telegram_token", "ha_token")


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
    agy_path: str = str(Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe")
    claude_path: str = "claude"
    codex_path: str = "codex"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    google_client_path: str = ""
    google_calendar_id: str = "primary"


def load_config(path: Path | None = None) -> KittConfig:
    target = path or default_config_path()
    if not target.exists():
        return KittConfig()
    raw = json.loads(target.read_text(encoding="utf-8"))
    defaults = asdict(KittConfig())
    merged = {k: raw.get(k, v) for k, v in defaults.items()}
    decrypted, had_plain = unprotect_fields(merged, SECRET_FIELDS)
    cfg = KittConfig(**decrypted)
    if had_plain:
        try:
            save_config(cfg, target)
        except OSError:
            pass
    return cfg


def save_config(cfg: KittConfig, path: Path | None = None) -> None:
    target = path or default_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    stored = protect_fields(asdict(cfg), SECRET_FIELDS)
    target.write_text(json.dumps(stored, indent=2, ensure_ascii=False), encoding="utf-8")


def redact_config(cfg: KittConfig) -> dict[str, object]:
    data = asdict(cfg)
    for key in SECRET_FIELDS:
        if data.get(key):
            data[key] = "***"
    return data
