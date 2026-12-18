import pytest

from kitt.brain.providers import (
    AntigravityBrain,
    ClaudeBrain,
    CodexBrain,
    OllamaBrain,
    create_brain,
)
from kitt.config import KittConfig


def test_brain_factory_selects_configured_provider():
    assert isinstance(create_brain(KittConfig(manager_brain="antigravity")), AntigravityBrain)
    assert isinstance(create_brain(KittConfig(manager_brain="claude")), ClaudeBrain)
    assert isinstance(create_brain(KittConfig(manager_brain="codex")), CodexBrain)
    assert isinstance(create_brain(KittConfig(manager_brain="ollama")), OllamaBrain)


@pytest.mark.asyncio
async def test_antigravity_brain_parses_dispatch_and_plain_fallback(monkeypatch):
    cfg = KittConfig(manager_brain="antigravity", antigravity_model="gemini-4-neon-medium", brain_persistent=False)
    brain = create_brain(cfg)
    seen_cmds = []

    async def fake_dispatch(cmd, stdin_text):
        seen_cmds.append(cmd)
        return (
            '```json\n'
            '{"kind":"dispatch","spoken_reply":"FIXER testlerini Claude ile başlattım.",'
            '"tasks":[{"agent":"claude","project_path":"C:/Users/demo/Desktop/fixer","prompt":"run pytest"}]}\n'
            '```'
        )

    monkeypatch.setattr(brain, "_invoke_cli", fake_dispatch)
    dec = await brain.decide("FIXER testlerini koştur", "ctx", "", ["antigravity", "claude"])
    assert "--model" in seen_cmds[0] and "gemini-4-neon-medium" in seen_cmds[0]
    assert dec.kind == "dispatch"
    assert len(dec.tasks) == 1
    assert dec.tasks[0].agent == "claude"
    assert dec.spoken_reply == "FIXER testlerini Claude ile başlattım."

    async def fake_envelope(cmd, stdin_text):
        return '{"result":"{\\"kind\\":\\"status\\",\\"spoken_reply\\":\\"Aktif görevleri listeliyorum.\\"}"}'

    monkeypatch.setattr(brain, "_invoke_cli", fake_envelope)
    dec_env = await brain.decide("ne durumda?", "", "", ["antigravity"])
    assert dec_env.kind == "status"

    async def fake_plain(cmd, stdin_text):
        return "Şu an tüm sistemler nominal."

    monkeypatch.setattr(brain, "_invoke_cli", fake_plain)
    dec_plain = await brain.decide("selam", "", "", ["antigravity"])
    assert dec_plain.kind == "direct_reply"
    assert "nominal" in dec_plain.spoken_reply


def test_brain_prompt_carries_kitt_3000_persona_and_schema():
    from kitt.brain.providers import build_brain_prompt

    prompt = build_brain_prompt("kimsin?", "", "", ["claude"])
    assert "Knight Industries Three Thousand" in prompt
    assert "@ad" not in prompt
    assert "spoken_reply" in prompt and '"kind"' in prompt
    assert "_silinecekler" in prompt
    assert prompt.rstrip().endswith("kimsin?")


@pytest.mark.asyncio
async def test_antigravity_session_sends_persona_once(monkeypatch):
    from kitt.brain import providers

    cfg = KittConfig(manager_brain="antigravity", antigravity_model="gemini-4-neon-low")
    brain = create_brain(cfg)
    sent = []

    async def fake_ask(self, text, timeout_s=120.0):
        sent.append(text)
        self.turns += 1
        return '{"kind":"direct_reply","spoken_reply":"Tamam."}'

    async def fake_start(self):
        return None

    monkeypatch.setattr(providers.CliSession, "ask", fake_ask)
    monkeypatch.setattr(providers.CliSession, "start", fake_start)
    await brain.decide("merhaba", "", "", ["claude"])
    await brain.decide("saat kaç", "", "", ["claude"])
    persona = providers.brain_system_prompt(brain.persona)
    assert persona in sent[0] and persona not in sent[1]
    assert brain._session.dialect == "agy" and "stream-json" in brain._session.cmd


def test_weather_summary_reads_the_forecast():
    from kitt.ui.hud_more import weather_summary

    data = {
        "name": "Bursa",
        "current": {"time": "2026-12-18T13:00", "temperature_2m": 9.4, "weather_code": 61, "wind_speed_10m": 12.2, "relative_humidity_2m": 81},
        "hourly": {
            "time": [f"2026-12-18T{h:02d}:00" for h in range(24)],
            "temperature_2m": [5 + h % 7 for h in range(24)],
            "precipitation_probability": [10 * (h % 8) for h in range(24)],
        },
    }
    text = weather_summary(data)
    assert text.startswith("Bursa: şu an 9°, yağmurlu") and "%70" in text
