from kitt.config import KittConfig, load_config, redact_config, save_config


def test_config_defaults_and_roundtrip(tmp_path):
    p = tmp_path / "config.json"
    cfg = KittConfig(telegram_token="12345:SECRET_TOKEN", allowed_user_id=987654)
    save_config(cfg, p)
    loaded = load_config(p)
    assert loaded.manager_brain == "antigravity"
    assert loaded.antigravity_model == "gemini-4-neon-medium"
    assert loaded.max_concurrent_agents == 2
    assert loaded.enabled_agents == {"antigravity": True, "claude": True, "codex": False}
    assert loaded.agent_priority == ["antigravity", "claude", "codex"]
    assert loaded.watchdog_seconds == 300
    assert loaded.hotkey == "ctrl+alt+k"
    assert loaded.allowed_user_id == 987654
    assert loaded.idle_rgb_mode == "restore"


def test_config_load_missing_returns_defaults(tmp_path):
    loaded = load_config(tmp_path / "missing.json")
    assert loaded.manager_brain == "antigravity"
    assert loaded.allowed_user_id == 0


def test_config_redaction_hides_token():
    cfg = KittConfig(telegram_token="9999:TOP_SECRET_VALUE", allowed_user_id=42)
    redacted = redact_config(cfg)
    assert "TOP_SECRET_VALUE" not in str(redacted)
    assert redacted["telegram_token"] == "***"
    assert redacted["allowed_user_id"] == 42
