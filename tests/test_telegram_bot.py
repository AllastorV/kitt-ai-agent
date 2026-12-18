import asyncio
from pathlib import Path

import pytest

from kitt.channels.telegram_bot import TelegramChannel
from kitt.config import KittConfig
from kitt.core.orchestrator import OrchestratorResponse
from kitt.core.safety import ApprovalGate


class FakeOrchestrator:
    def __init__(self, resp: OrchestratorResponse) -> None:
        self._resp = resp
        self.calls = []

    async def handle_input(self, text: str, origin: str = "telegram", attachments=None, spoken=False) -> OrchestratorResponse:
        self.calls.append((text, origin))
        return self._resp


class FakeTTS:
    def __init__(self, tmp_path: Path) -> None:
        self._ogg = tmp_path / "reply.ogg"
        self._ogg.write_bytes(b"OggS")
        self.calls = []

    async def synthesize_ogg(self, text: str) -> Path:
        self.calls.append(text)
        return self._ogg


@pytest.mark.asyncio
async def test_telegram_strict_allowlist_and_voice_toggle(tmp_path):
    unconfigured = TelegramChannel(KittConfig(allowed_user_id=0), None, None, None, ApprovalGate())
    assert unconfigured.is_authorized(12345) is False
    assert unconfigured.is_authorized(0) is False
    assert unconfigured.is_authorized(None) is False

    ch = TelegramChannel(KittConfig(allowed_user_id=777001), None, None, None, ApprovalGate())
    assert ch.is_authorized(777001) is True
    assert ch.is_authorized(999999) is False
    assert ch.is_authorized(None) is False
    assert ch.voice_enabled is True
    assert ch.set_voice_mode(False) is False
    assert ch.voice_enabled is False
    assert ch.set_voice_mode(True) is True


@pytest.mark.asyncio
async def test_telegram_routing_voice_vs_text_and_approval_callback(tmp_path):
    orch = FakeOrchestrator(
        OrchestratorResponse(spoken_text="Testler geçti.", code_or_log="18 passed", origin="telegram")
    )
    tts = FakeTTS(tmp_path)
    gate = ApprovalGate()
    ch = TelegramChannel(KittConfig(allowed_user_id=777001), orch, None, tts, gate)

    sent_voices = []
    sent_texts = []

    async def send_voice(chat_id, ogg_path):
        sent_voices.append((chat_id, ogg_path))

    async def send_text(chat_id, text):
        sent_texts.append((chat_id, text))

    await ch.process_text_message(999999, 999999, "hack", send_voice, send_text)
    assert orch.calls == [] and sent_voices == [] and sent_texts == []

    await ch.process_text_message(777001, 777001, "durum", send_voice, send_text)
    assert orch.calls == [("durum", "telegram")]
    assert len(sent_voices) == 1
    assert len(sent_texts) == 1 and "18 passed" in sent_texts[0][1]

    ch.set_voice_mode(False)
    await ch.process_text_message(777001, 777001, "sessiz test", send_voice, send_text)
    assert len(sent_voices) == 1
    assert len(sent_texts) == 2 and "Testler geçti." in sent_texts[1][1]

    ch.set_voice_mode(True)
    tts.silent = True
    await ch.process_text_message(777001, 777001, "yazı", send_voice, send_text)
    assert len(sent_voices) == 1
    assert len(sent_texts) == 3 and "Testler geçti." in sent_texts[2][1]
    tts.silent = False

    waiter = asyncio.create_task(gate.request_approval("req1", "git push", timeout_s=2.0))
    await asyncio.sleep(0.02)
    assert ch.handle_approval_callback(999999, "approve:req1") is False
    assert "req1" in gate.pending_ids()
    assert ch.handle_approval_callback(777001, "approve:req1") is True
    assert await waiter is True
