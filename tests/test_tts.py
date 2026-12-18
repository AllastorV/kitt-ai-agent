import array
import asyncio
import math
import time
import wave

import pytest

from kitt.config import KittConfig
from kitt.core.events import EventBus, KittState
from kitt.voice.tts import KittTTS, _apply_micro_glitch, _trim_silence, split_sentences


def test_split_sentences_turkish_and_long_clauses():
    parts = split_sentences("Sistemler aktif. FIXER testleri temiz geçti! Başka bir görev var mı?")
    assert len(parts) == 3
    assert parts[0] == "Sistemler aktif."
    long_text = " ".join(["kelime"] * 60)
    chunks = split_sentences(long_text, max_chars=80)
    assert len(chunks) >= 4
    assert all(len(c) <= 80 for c in chunks)


def test_convert_wav_to_ogg_invokes_ffmpeg(tmp_path, monkeypatch):
    tts = KittTTS(KittConfig(voice_ref_path=str(tmp_path / "ref.wav")), EventBus())
    wav = tmp_path / "sample.wav"
    wav.write_bytes(b"RIFF")
    calls = []

    def fake_ffmpeg(src, dst):
        calls.append((src, dst))
        dst.write_bytes(b"OggS")
        return dst

    monkeypatch.setattr(tts, "_run_ffmpeg_to_ogg", fake_ffmpeg)
    ogg = tts._convert_wav_to_ogg(wav)
    assert ogg.suffix == ".ogg"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_speak_desktop_emits_rms_and_state_transitions(tmp_path, monkeypatch):
    bus = EventBus()
    states = []
    amps = []
    bus.subscribe_state(lambda s, d: states.append(s))
    bus.subscribe_amplitude(lambda v: amps.append(v))

    wav_path = tmp_path / "tone.wav"
    samples = array.array("h", [int(14000 * math.sin(2 * math.pi * 220 * i / 24000)) for i in range(2400)])
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(samples.tobytes())

    tts = KittTTS(KittConfig(voice_ref_path=str(tmp_path / "ref.wav")), bus)

    async def fake_synth(text):
        return wav_path

    monkeypatch.setattr(tts, "synthesize_wav", fake_synth)
    monkeypatch.setattr(
        tts, "_play_pcm_stream", lambda pcm, rate, on_rms, on_bands=None: [on_rms(0.5), on_rms(0.0)]
    )

    await tts.speak_desktop("Sistemler çevrimiçi.")
    assert states == [KittState.SPEAKING, KittState.IDLE]
    assert max(amps) >= 0.5
    assert amps[-1] == 0.0


def _write_tone(path, freq=220, n=2400, rate=24000):
    samples = array.array("h", [int(14000 * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)])
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())
    return samples


@pytest.mark.asyncio
async def test_barge_in_before_playback_skips_reply_and_keeps_listening_state(tmp_path, monkeypatch):
    bus = EventBus()
    wav_path = tmp_path / "tone.wav"
    _write_tone(wav_path)
    tts = KittTTS(KittConfig(), bus)
    played = []

    async def fake_synth(text):
        tts.stop_playback()
        bus.set_state(KittState.LISTENING, "mic")
        return wav_path

    monkeypatch.setattr(tts, "synthesize_wav", fake_synth)
    monkeypatch.setattr(tts, "_play_pcm_stream", lambda *a, **k: played.append(1))
    await tts.speak_desktop("uzun bir yanıt")
    assert played == []
    assert bus.current_state == KittState.LISTENING
    assert tts.is_busy is False


@pytest.mark.asyncio
async def test_play_ack_synthesizes_once_then_reuses_cache(tmp_path, monkeypatch):
    tts = KittTTS(KittConfig(), EventBus(), ack_dir=tmp_path / "acks")
    tone = tmp_path / "tone.wav"
    _write_tone(tone)
    synth_calls = []

    async def fake_synth(text, output_wav=None):
        synth_calls.append(text)
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        output_wav.write_bytes(tone.read_bytes())
        return output_wav

    monkeypatch.setattr(tts, "synthesize_wav", fake_synth)
    monkeypatch.setattr(tts, "_play_pcm_stream", lambda *a, **k: True)
    monkeypatch.setattr("kitt.voice.tts.random.choice", lambda seq: seq[0])
    await tts.play_ack()
    await tts.play_ack()
    assert len(synth_calls) == 1
    assert len(list((tmp_path / "acks").glob("ack_*.wav"))) == 1


def test_compute_bands_peaks_in_tone_band():
    from kitt.voice.audio import BandNormalizer, compute_bands

    rate = 24000
    samples = array.array("h", [int(14000 * math.sin(2 * math.pi * 1000 * i / rate)) for i in range(400)])
    bands = BandNormalizer()(compute_bands(samples.tobytes(), rate))
    assert len(bands) == 16
    peak_idx = bands.index(max(bands))
    assert max(bands) == pytest.approx(1.0)
    assert 7 <= peak_idx <= 10
    assert compute_bands(b"", rate) == [0.0] * 16


def test_trim_silence_removes_dead_edges():
    import numpy as np

    arr = np.concatenate([np.zeros(4800, dtype=np.float32), np.full(2400, 0.2, dtype=np.float32), np.zeros(4800, dtype=np.float32)])
    trimmed = _trim_silence(arr, 24000, threshold=0.012, pad_ms=20)
    assert trimmed.size < arr.size
    assert trimmed.size >= 2400


def test_micro_glitch_preserves_shape_and_dtype():
    import numpy as np

    arr = np.full(24000, 0.25, dtype=np.float32)
    out = _apply_micro_glitch(arr, 24000)
    assert out.shape == arr.shape
    assert out.dtype == arr.dtype


def test_release_vram_if_idle():
    tts = KittTTS(KittConfig(), EventBus())
    tts._model = object()
    tts._last_used = time.monotonic()
    assert tts.release_vram_if_idle(idle_seconds=300.0) is False
    tts._last_used = time.monotonic() - 400.0
    assert tts.release_vram_if_idle(idle_seconds=300.0) is True
    assert tts._model is None


@pytest.mark.asyncio
async def test_speak_desktop_starts_playing_before_last_sentence_is_made(tmp_path, monkeypatch):
    bus = EventBus()
    tone = tmp_path / "tone.wav"
    _write_tone(tone)
    tts = KittTTS(KittConfig(), bus)
    log = []

    async def fake_synth(text, output_wav=None):
        await asyncio.sleep(0.01)
        log.append(("synth", text))
        out = tmp_path / f"s{len(log)}.wav"
        out.write_bytes(tone.read_bytes())
        return out

    def fake_play(pcm, rate, on_rms, on_bands=None):
        log.append(("play", rate))
        time.sleep(0.02)

    monkeypatch.setattr(tts, "synthesize_wav", fake_synth)
    monkeypatch.setattr(tts, "_play_pcm_stream", fake_play)
    await tts.speak_desktop("Bir. İki. Üç.")
    kinds = [k for k, _ in log]
    assert kinds.count("play") == 3
    assert kinds.index("play") < len(kinds) - 1 - kinds[::-1].index("synth")
    assert bus.current_state == KittState.IDLE
    assert not list(tmp_path.glob("s*.wav"))


@pytest.mark.asyncio
async def test_play_wait_uses_given_phrase_and_cache(tmp_path, monkeypatch):
    tts = KittTTS(KittConfig(), EventBus(), ack_dir=tmp_path / "acks")
    tone = tmp_path / "tone.wav"
    _write_tone(tone)
    said = []

    async def fake_synth(text, output_wav=None):
        said.append(text)
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        output_wav.write_bytes(tone.read_bytes())
        return output_wav

    monkeypatch.setattr(tts, "synthesize_wav", fake_synth)
    monkeypatch.setattr(tts, "_play_pcm_stream", lambda *a, **k: True)
    phrase = tts.wait_phrase(9)
    assert phrase
    assert await tts.play_wait(9, phrase) == phrase
    await tts.play_wait(9, phrase)
    assert said == [phrase]


@pytest.mark.asyncio
async def test_silent_mode_never_synthesizes_and_returns_to_idle(tmp_path, monkeypatch):
    bus = EventBus()
    tts = KittTTS(KittConfig(silent_mode=True), bus, ack_dir=tmp_path / "acks")
    calls = []

    async def fake_synth(*a, **k):
        calls.append(a)
        raise AssertionError("silent mode synthesized")

    monkeypatch.setattr(tts, "synthesize_wav", fake_synth)
    monkeypatch.setattr(tts, "_play_pcm_stream", lambda *a, **k: calls.append("play"))
    bus.set_state(KittState.THINKING, "stt")
    await tts.speak_desktop("Merhaba. Nasılsın?")
    await tts.play_ack()
    await tts.play_wait(0)
    await tts.play_turbo()
    assert calls == [] and not tts.is_busy
    assert bus.current_state == KittState.IDLE
    tts.update_config(KittConfig(silent_mode=False))
    assert tts.silent is False
