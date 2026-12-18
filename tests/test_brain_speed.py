import json
import os
import sys
import textwrap
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from kitt.brain.providers import (
    AnthropicBrain,
    ClaudeBrain,
    OllamaBrain,
    brain_system_prompt,
    brain_turn_prompt,
    build_brain_prompt,
    create_brain,
    read_ollama_stream,
)
from kitt.config import KittConfig, load_config, save_config
from kitt.core.orchestrator import KittOrchestrator

FAKE_CLAUDE = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys
    args = sys.argv[1:]
    system = args[args.index("--system-prompt") + 1] if "--system-prompt" in args else ""
    model = args[args.index("--model") + 1] if "--model" in args else ""
    print(json.dumps({{"type": "system", "subtype": "init"}}), flush=True)
    turn = 0
    for line in sys.stdin:
        msg = json.loads(line)
        text = msg["message"]["content"]
        turn += 1
        if "PATLA" in text:
            print(json.dumps({{"type": "result", "is_error": True, "result": "boom"}}), flush=True)
            continue
        reply = {{"kind": "direct_reply", "spoken_reply": f"{{os.getpid()}}|{{turn}}|{{'history' in text}}|{{bool(system)}}|{{model}}"}}
        print(json.dumps({{"type": "assistant"}}), flush=True)
        print(json.dumps({{"type": "result", "is_error": False, "result": json.dumps(reply)}}), flush=True)
    """
)


def _fake_claude(tmp_path: Path) -> str:
    path = tmp_path / "claude"
    path.write_text(FAKE_CLAUDE.format(python=sys.executable), encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def _parts(decision) -> list[str]:
    return decision.spoken_reply.split("|")


def test_prompt_split_matches_full_prompt():
    now = datetime(2026, 12, 17, 10, 30).astimezone()
    full = build_brain_prompt("selam", "ctx", "görev", ["claude"], "U: a\nK: b", ["C:/a.txt"], "kitt", now, "kural")
    split = brain_system_prompt("kitt", "kural") + "\n\n" + brain_turn_prompt(
        "selam", "ctx", "görev", ["claude"], "U: a\nK: b", ["C:/a.txt"], now
    )
    assert full == split


@pytest.mark.skipif(os.name == "nt", reason="posix fake cli")
@pytest.mark.asyncio
async def test_persistent_claude_reuses_one_process(tmp_path):
    cfg = KittConfig(manager_brain="claude", claude_path=_fake_claude(tmp_path), claude_model="haiku")
    brain = create_brain(cfg)
    try:
        first = _parts(await brain.decide("bir", "", "", ["claude"], history="U: eski"))
        second = _parts(await brain.decide("iki", "", "", ["claude"], history="U: eski"))
        assert first[0] == second[0]
        assert (first[1], second[1]) == ("1", "2")
        assert first[2] == "True" and second[2] == "False"
        assert first[3] == "True" and first[4] == "haiku"
        brain.reset()
        third = _parts(await brain.decide("üç", "", "", ["claude"]))
        assert third[0] != first[0] and third[1] == "1"
    finally:
        await brain.close()


@pytest.mark.skipif(os.name == "nt", reason="posix fake cli")
@pytest.mark.asyncio
async def test_persistent_claude_error_restarts_session(tmp_path):
    cfg = KittConfig(manager_brain="claude", claude_path=_fake_claude(tmp_path))
    brain = create_brain(cfg)
    try:
        first = _parts(await brain.decide("bir", "", "", []))
        with pytest.raises(RuntimeError):
            await brain.decide("PATLA", "", "", [])
        after = _parts(await brain.decide("iki", "", "", []))
        assert after[0] != first[0]
    finally:
        await brain.close()


@pytest.mark.asyncio
async def test_claude_uses_one_shot_for_attachments_and_when_disabled(monkeypatch):
    seen = []

    async def fake_cli(cmd, stdin_text):
        seen.append(cmd)
        return '{"kind":"direct_reply","spoken_reply":"tamam"}'

    brain = create_brain(KittConfig(manager_brain="claude", claude_model="sonnet"))
    monkeypatch.setattr(brain, "_invoke_cli", fake_cli)
    await brain.decide("bak", "", "", [], attachments=["/tmp/a.txt"])
    assert "--allowedTools" in seen[-1] and seen[-1][seen[-1].index("--model") + 1] == "sonnet"
    off = create_brain(KittConfig(manager_brain="claude", brain_persistent=False))
    monkeypatch.setattr(off, "_invoke_cli", fake_cli)
    await off.decide("selam", "", "", [])
    assert "--output-format" in seen[-1] and "--model" not in seen[-1]
    assert off._session is None


def test_read_ollama_stream_joins_chunks():
    lines = [
        b'{"response":"{\\"kind\\":","done":false}\n',
        b"\n",
        b'{"response":"\\"direct_reply\\"}","done":false}\n',
        b'{"response":"","done":true}\n',
        b'{"response":"FAZLA"}\n',
    ]
    assert read_ollama_stream(lines) == '{"kind":"direct_reply"}'
    with pytest.raises(RuntimeError):
        read_ollama_stream([b'{"error":"model yok"}'])


@pytest.mark.asyncio
async def test_ollama_streams_with_keep_alive(monkeypatch):
    sent = {}

    class Resp(list):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout):
        sent.update(json.loads(req.data))
        return Resp([b'{"response":"{\\"kind\\":\\"direct_reply\\",\\"spoken_reply\\":\\"merhaba\\"}","done":true}'])

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    brain = OllamaBrain(KittConfig(manager_brain="ollama", ollama_keep_alive="45m"))
    dec = await brain.decide("selam", "", "", [])
    assert dec.spoken_reply == "merhaba"
    assert sent["stream"] is True and sent["keep_alive"] == "45m"


class _FakeMessages:
    def __init__(self, resp):
        self.calls = []
        self._resp = resp

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._resp


def _fake_client(resp):
    plain = _FakeMessages(resp)
    beta = _FakeMessages(resp)
    return SimpleNamespace(messages=plain, beta=SimpleNamespace(messages=beta)), plain, beta


@pytest.mark.asyncio
async def test_anthropic_brain_caches_system_and_uses_fallbacks():
    resp = SimpleNamespace(
        stop_reason="end_turn",
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text='{"kind":"direct_reply","spoken_reply":"hazır"}'),
        ],
    )
    client, plain, beta = _fake_client(resp)
    brain = create_brain(KittConfig(manager_brain="anthropic", api_model="claude-opus-5-5", api_effort="low"))
    assert isinstance(brain, AnthropicBrain)
    brain._client = client
    dec = await brain.decide("selam", "ctx", "", ["claude"], history="U: eski")
    assert dec.spoken_reply == "hazır"
    call = beta.calls[0]
    assert call["fallbacks"] == "default" and call["betas"] == ["server-side-fallback-2026-07-01"]
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert call["output_config"] == {"effort": "low"}
    assert "selam" in call["messages"][0]["content"] and "selam" not in call["system"][0]["text"]
    assert not plain.calls


@pytest.mark.asyncio
async def test_anthropic_brain_haiku_and_refusal():
    resp = SimpleNamespace(stop_reason="refusal", content=[])
    client, plain, beta = _fake_client(resp)
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5", api_effort="bogus"))
    brain._client = client
    dec = await brain.decide("selam", "", "", [])
    assert dec.kind == "direct_reply" and dec.spoken_reply
    assert plain.calls[0]["output_config"] == {"effort": "low"} and not beta.calls


def test_speed_settings_round_trip(tmp_path):
    cfg = KittConfig()
    assert cfg.brain_persistent and cfg.brain_history_turns == 6 and cfg.tts_keep_loaded_minutes == 20.0
    path = tmp_path / "cfg.json"
    save_config(
        KittConfig(manager_brain="anthropic", claude_model="haiku", stt_engine="server", tts_keep_loaded_minutes=0.0),
        path,
    )
    back = load_config(path)
    assert (back.manager_brain, back.claude_model, back.stt_engine, back.tts_keep_loaded_minutes) == (
        "anthropic",
        "haiku",
        "server",
        0.0,
    )


def test_orchestrator_history_follows_settings_and_reset_reaches_brain(tmp_path):
    class Brain:
        persona = "kitt"
        resets = 0

        def reset(self):
            Brain.resets += 1

    orch = KittOrchestrator(
        cfg=KittConfig(), bus=None, brain=Brain(), obsidian=None, agents=None, approval_gate=None, history_turns=6
    )
    orch.update_config(KittConfig(brain_history_turns=3), Brain())
    assert orch._history.maxlen == 3
    orch.clear_history()
    assert Brain.resets == 1


@pytest.mark.skipif(os.name == "nt", reason="posix fake cli")
@pytest.mark.asyncio
async def test_persistent_claude_falls_back_when_session_cannot_start(tmp_path, monkeypatch):
    broken = tmp_path / "claude"
    broken.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(2)\n", encoding="utf-8")
    broken.chmod(0o755)
    brain = create_brain(KittConfig(manager_brain="claude", claude_path=str(broken)))

    async def fake_cli(cmd, stdin_text):
        return '{"kind":"direct_reply","spoken_reply":"tek sefer"}'

    monkeypatch.setattr(brain, "_invoke_cli", fake_cli)
    assert (await brain.decide("selam", "", "", [])).spoken_reply == "tek sefer"
    assert (await brain.decide("yine", "", "", [])).spoken_reply == "tek sefer"
    await brain.close()


def test_brain_knows_silent_mode_commands():
    from kitt.core.i18n import language, set_language

    prev = language()
    try:
        for lang in ("tr", "en"):
            set_language(lang)
            system = brain_system_prompt()
            assert "silent_on" in system and "silent_off" in system
    finally:
        set_language(prev)
