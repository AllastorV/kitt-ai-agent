import array
import math
import os

import pytest

from kitt.voice.audio import Downsampler, compute_rms
from kitt.voice.hotkey import MOD_ALT, MOD_CONTROL, parse_hotkey
from kitt.voice.stt import LocalWhisperSTT
from kitt.voice.vad import analyse_vad, is_hallucination


def test_vad_and_turkish_hallucination_filter():
    quiet = [0.001] * 30
    assert analyse_vad(quiet, chunk_seconds=0.064) is False
    speech = [0.001] * 10 + [0.08] * 10 + [0.001] * 10
    assert analyse_vad(speech, chunk_seconds=0.064) is True
    assert is_hallucination("Altyazı M.K.") is True
    assert is_hallucination("Abone olmayı unutmayın!") is True
    assert is_hallucination("Thanks for watching!") is True
    assert is_hallucination("FIXER testlerini çalıştır") is False


def test_parse_hotkey_valid_and_invalid():
    mods, vk = parse_hotkey("ctrl+alt+k")
    assert mods & MOD_CONTROL
    assert mods & MOD_ALT
    assert vk == ord("K")
    with pytest.raises(ValueError):
        parse_hotkey("k")
    with pytest.raises(ValueError):
        parse_hotkey("ctrl+notakey")


def test_downsampler_and_compute_rms():
    ds = Downsampler(rate=48000, channels=2)
    frames = 480
    samples = array.array("h")
    for i in range(frames):
        val = int(16000 * math.sin(2 * math.pi * 440 * i / 48000))
        samples.append(val)
        samples.append(val)
    out = ds.process(samples.tobytes())
    assert len(out) > 0
    rms = compute_rms(out)
    assert 0.1 < rms <= 1.0
    assert compute_rms(b"\x00\x00" * 100) == 0.0


def test_local_whisper_stt_converts_ogg_and_filters_hallucination(tmp_path, monkeypatch):
    cli = tmp_path / "whisper-cli.exe"
    model = tmp_path / "ggml-base.bin"
    cli.write_bytes(b"bin")
    model.write_bytes(b"mdl")
    ogg = tmp_path / "note.ogg"
    ogg.write_bytes(b"OggS")

    stt = LocalWhisperSTT(whisper_cli_path=cli, model_path=model)
    ffmpeg_calls = []

    def fake_ffmpeg(src, dst):
        ffmpeg_calls.append((src, dst))
        dst.write_bytes(b"RIFF")
        return dst

    monkeypatch.setattr(stt, "_to_wav16k", fake_ffmpeg)
    monkeypatch.setattr(stt, "_run_whisper", lambda wav, lang: "Altyazı M.K.")
    assert stt.transcribe_file(ogg, language="tr") == ""
    assert len(ffmpeg_calls) == 1

    monkeypatch.setattr(stt, "_run_whisper", lambda wav, lang: "TEMPORAL panelini kontrol et")
    assert stt.transcribe_file(ogg, language="tr") == "TEMPORAL panelini kontrol et"


FAKE_SERVER = """#!{python}
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
args = sys.argv[1:]
port = int(args[args.index("--port") + 1])
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        self.send_response(404)
        self.end_headers()
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        lang = "tr" if b'name="language"\\r\\n\\r\\ntr' in body else "?"
        out = json.dumps({{"text": "  sunucu  " + lang + " " + str(b"RIFF" in body) + "  "}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)
HTTPServer(("127.0.0.1", port), H).serve_forever()
"""


def _whisper_dir(tmp_path, server: bool):
    import sys as _sys

    (tmp_path / "whisper-cli.exe").write_text("x")
    model = tmp_path / "ggml-small.bin"
    model.write_text("x")
    if server:
        exe = tmp_path / "whisper-server"
        exe.write_text(FAKE_SERVER.format(python=_sys.executable))
        exe.chmod(0o755)
    return tmp_path / "whisper-cli.exe", model


def test_stt_engine_selection(tmp_path):
    cli, model = _whisper_dir(tmp_path, server=True)
    assert LocalWhisperSTT(whisper_cli_path=cli, model_path=model).engine() == "server"
    assert LocalWhisperSTT(whisper_cli_path=cli, model_path=model, engine="cli").engine() == "cli"
    assert LocalWhisperSTT(whisper_cli_path=cli, model_path=model, engine="faster-whisper").engine() == "faster-whisper"
    plain = tmp_path / "plain"
    plain.mkdir()
    cli2, model2 = _whisper_dir(plain, server=False)
    assert LocalWhisperSTT(whisper_cli_path=cli2, model_path=model2, engine="server").engine() == "cli"
    stt = LocalWhisperSTT(whisper_cli_path=cli, model_path=model)
    assert stt.engine() == "server"
    stt._server._mark_failed()
    assert stt.engine() == "cli"


@pytest.mark.skipif(os.name == "nt", reason="posix fake server")
def test_whisper_server_stays_up_between_turns(tmp_path):
    cli, model = _whisper_dir(tmp_path, server=True)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF0000WAVE")
    stt = LocalWhisperSTT(whisper_cli_path=cli, model_path=model)
    try:
        stt.warm_up()
        proc = stt._server._proc
        assert stt.transcribe_file(wav, language="tr") == "sunucu tr True"
        assert stt.transcribe_file(wav, language="tr") == "sunucu tr True"
        assert stt._server._proc is proc
    finally:
        stt.close()
    assert stt._server._proc is None


def test_vad_accepts_speech_that_fills_the_whole_clip():
    import random

    from kitt.voice.vad import analyse_vad

    rng = random.Random(3)
    speech = [10 ** (rng.uniform(-26, -16) / 20) for _ in range(40)]
    assert analyse_vad(speech, 0.064)
    assert not analyse_vad([10 ** (rng.uniform(-62, -58) / 20) for _ in range(40)], 0.064)


def test_recorder_flags_a_muted_microphone():
    from kitt.voice.audio import MicRecorder

    rec = MicRecorder()
    rec._chunks = [b"\x00\x00" * 512] * 10
    rec._rms_history = [0.0] * 10
    assert rec.stop() is None and rec.silent
    rec._chunks = [b"\x00\x00" * 512] * 10
    rec._rms_history = [0.001] * 10
    rec.stop()
    assert not rec.silent


def test_console_programs_start_without_a_window():
    import subprocess

    from kitt.agents.base import _spawn_kwargs

    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert _spawn_kwargs().get("creationflags", flag) & flag == flag


def test_error_state_clears_itself(monkeypatch):
    import time

    from kitt.core import events
    from kitt.core.events import EventBus, KittState

    monkeypatch.setattr(events, "ERROR_HOLD_S", 0.05)
    bus = EventBus()
    bus.set_state(KittState.ERROR, "boom")
    time.sleep(0.2)
    assert bus.current_state == KittState.IDLE
    bus.set_state(KittState.ERROR, "boom")
    bus.set_state(KittState.THINKING, "")
    time.sleep(0.2)
    assert bus.current_state == KittState.THINKING


def test_library_warnings_with_emoji_never_break_on_a_legacy_console(monkeypatch, tmp_path):
    import io
    import logging
    import sys

    import kitt.app as app

    monkeypatch.setattr(app, "default_config_path", lambda: tmp_path / "config.json")
    legacy = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stderr", legacy)
    root, kitt_log = logging.getLogger(), logging.getLogger("kitt")
    saved = (list(root.handlers), list(kitt_log.handlers))
    root.handlers, kitt_log.handlers = [], []
    try:
        app._setup_logging()
        logging.getLogger("chatterbox.models.t3").warning("\U0001f6a8 Detected 2x repetition of token 5")
        for h in root.handlers + kitt_log.handlers:
            h.flush()
        assert "\U0001f6a8 Detected" in (tmp_path / "kitt.log").read_text(encoding="utf-8")
    finally:
        for h in root.handlers + kitt_log.handlers:
            h.close()
        root.handlers, kitt_log.handlers = saved


def test_recorder_stops_after_five_quiet_seconds():
    from kitt.voice.audio import MicRecorder

    rec = MicRecorder()
    rec._chunk_seconds = 0.064
    window = int(5.0 / 0.064)
    rec._rms_history = [0.001] * (window - 1)
    assert not rec._silence_reached()
    rec._rms_history = [0.001] * 8 + [0.05] * 20 + [0.001] * window
    assert rec._silence_reached()
    rec._rms_history = [0.001] * 8 + [0.001] * (window - 10) + [0.05] * 10
    assert not rec._silence_reached()
    rec.silence_s = 0
    assert not MicRecorder(silence_s=0)._silence_reached()


def test_stt_vocabulary_prompt_names_the_user():
    from kitt.core.naming import set_user_name
    from kitt.voice.stt import vocabulary_prompt

    set_user_name("Alex")
    assert vocabulary_prompt().startswith("Alex, K.I.T.T., K.A.R.R.")
