from __future__ import annotations

import asyncio
import gc
import hashlib
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from collections import deque
from pathlib import Path
from typing import Callable

from kitt.config import KittConfig, default_config_path
from kitt.core.events import EventBus, KittState
from kitt.voice.audio import BandNormalizer, compute_bands, compute_rms
from kitt.core.naming import fill
from kitt.core.i18n import language, t
from kitt.core.waiting import SpeechFeed, pipelined

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FFMPEG_TIMEOUT_S = 120.0

ACK_PHRASES = (
    "Bakıyorum, @ad.",
    "Anlaşıldı. Bir saniye.",
    "İşleniyor.",
    "Hemen kontrol ediyorum.",
)

WAIT_PHRASES = (
    ("Hâlâ üzerinde çalışıyorum, @ad.", "Biraz uzun sürdü, bekle.", "Hâlâ buradayım."),
    ("Neredeyse hazır.", "Az kaldı, @ad.", "Son kontrolleri yapıyorum."),
    ("Bu iş uzun sürüyor, @ad. Bitince söyleyeceğim.", "Hâlâ düşünüyorum, birazdan dönerim."),
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def split_sentences(text: str, max_chars: int = 180) -> list[str]:
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return []
    raw_parts = _SENTENCE_SPLIT_RE.split(cleaned)
    out: list[str] = []
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        if len(part) <= max_chars:
            out.append(part)
            continue
        words = part.split(" ")
        buf = ""
        for word in words:
            candidate = f"{buf} {word}".strip()
            if len(candidate) <= max_chars:
                buf = candidate
            else:
                if buf:
                    out.append(buf)
                buf = word
        if buf:
            out.append(buf)
    return out


def _trim_silence(arr, sr: int, threshold: float = 0.012, pad_ms: int = 40):
    import numpy as np

    if arr.size == 0:
        return arr
    active = np.where(np.abs(arr) >= threshold)[0]
    if active.size == 0:
        return arr
    pad = int(sr * pad_ms / 1000)
    start = max(0, int(active[0]) - pad)
    end = min(arr.size, int(active[-1]) + pad + 1)
    return arr[start:end]


def _apply_micro_glitch(arr, sr: int):
    import numpy as np

    if arr.size < int(sr * 0.8):
        return arr
    out = arr.copy()
    sl = int(sr * 0.018)
    for frac in (0.14, 0.68):
        idx = int(arr.size * frac)
        if idx + sl * 2 < arr.size and float(np.max(np.abs(arr[idx : idx + sl]))) > 0.03:
            out[idx : idx + sl * 2] = np.concatenate([arr[idx : idx + sl], arr[idx : idx + sl] * 0.85])
    return out


_KITT_FX_GRAPH = (
    "[0:a]highpass=f=95,lowpass=f=7600,"
    "equalizer=f=140:t=q:w=1.2:g=2.5,equalizer=f=2500:t=q:w=1.4:g=3.2,"
    "aecho=0.85:0.88:5|9|14:0.28|0.18|0.10,"
    "flanger=delay=2.5:depth=1.8:regen=25:width=50:speed=2.2,"
    "asplit=2[dry][wet];"
    "[wet]acrusher=bits=9:mode=log:aa=1:samples=4,volume=0.38[w];"
    "[dry]volume=0.62[d];"
    "[d][w]amix=inputs=2:normalize=0,"
    "acompressor=threshold=-18dB:ratio=2.5:attack=10:release=80,"
    "loudnorm=I=-16:TP=-1.5:LRA=9[out]"
)

_KARR_FX_GRAPH = (
    _KITT_FX_GRAPH.replace("[0:a]highpass=f=95", "[0:a]asetrate=20880,aresample=24000,highpass=f=70")
    .replace("acrusher=bits=9", "acrusher=bits=6")
    .replace("volume=0.38[w]", "volume=0.55[w]")
    .replace("speed=2.2", "speed=0.6")
)


def turbo_whoosh(rate: int = 24000, seconds: float = 1.6, seed: int = 7) -> bytes:
    import numpy as np

    n = int(rate * seconds)
    t = np.arange(n) / rate
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n)
    sweep = np.exp(np.linspace(np.log(180.0), np.log(5200.0), n))
    phase = 2 * np.pi * np.cumsum(sweep) / rate
    bright = np.convolve(noise, np.ones(6) / 6, mode="same") * (0.25 + 0.75 * (t / seconds))
    rumble = np.sin(2 * np.pi * 55 * t) * 0.6 + np.sin(phase) * 0.35
    env = np.minimum(1.0, t / 0.25) * np.exp(-np.maximum(0.0, t - seconds * 0.65) * 6.0)
    sig = (bright * 0.55 + rumble * 0.45) * env
    sig = sig / (np.max(np.abs(sig)) + 1e-9) * 0.8
    return (sig * 32767).astype(np.int16).tobytes()


class KittTTS:
    def __init__(
        self,
        cfg: KittConfig,
        bus: EventBus,
        ffmpeg_path: str | None = None,
        exaggeration: float = 0.25,
        cfg_weight: float = 0.45,
        temperature: float = 0.55,
        ack_dir: Path | None = None,
    ) -> None:
        self._cfg = cfg
        self._bus = bus
        self._ffmpeg = ffmpeg_path or shutil.which("ffmpeg") or "ffmpeg"
        self._exaggeration = exaggeration
        self._cfg_weight = cfg_weight
        self._temperature = temperature
        self._model = None
        self._lock = threading.Lock()
        self._last_used = 0.0
        self._sample_rate = 24000
        self._stop_play = threading.Event()
        self._cancel_gen = 0
        self._play_lock: asyncio.Lock | None = None
        self._busy = 0
        self._recent: deque[str] = deque(maxlen=4)
        self._ack_dir = ack_dir or (default_config_path().parent / "acks")
        self.persona = "kitt"
        self.silent = bool(getattr(cfg, "silent_mode", False))
        bus.subscribe_mode(self._on_mode)

    def _on_mode(self, name: str, value: float) -> None:
        if name == "karr":
            self.persona = "karr" if value >= 0.5 else "kitt"

    def update_config(self, cfg: KittConfig) -> None:
        self._cfg = cfg
        self.silent = bool(getattr(cfg, "silent_mode", False))

    def _ensure_model(self):
        if self._model is None:
            import torch
            from chatterbox.mtl_tts import ChatterboxMultilingualTTS

            device = "cuda" if torch.cuda.is_available() else "cpu"
            self._model = ChatterboxMultilingualTTS.from_pretrained(device=device)
            self._sample_rate = int(getattr(self._model, "sr", 24000))
        self._last_used = time.monotonic()
        return self._model

    def release_vram_if_idle(self, idle_seconds: float = 300.0) -> bool:
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self._model is None:
                return False
            if (time.monotonic() - self._last_used) < idle_seconds:
                return False
            self._model = None
            gc.collect()
            try:
                import torch

                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass
            return True
        finally:
            self._lock.release()

    def _synthesize_sync(self, text: str, output_wav: Path) -> Path:
        import numpy as np
        import soundfile as sf

        with self._lock:
            model = self._ensure_model()
            ref_path = Path(self._cfg.voice_ref_path)
            audio_prompt = str(ref_path) if self._cfg.voice_ref_path and ref_path.is_file() else None
            sentences = split_sentences(text)
            if not sentences:
                raise ValueError("Bos metin seslendirilemez")
            pause = np.zeros(int(self._sample_rate * 0.12), dtype=np.float32)
            pieces: list[np.ndarray] = []
            for idx, sentence in enumerate(sentences):
                wav_tensor = model.generate(
                    sentence,
                    language_id=language(),
                    audio_prompt_path=audio_prompt,
                    exaggeration=self._exaggeration,
                    cfg_weight=self._cfg_weight,
                    temperature=self._temperature,
                    repetition_penalty=2.0,
                )
                arr = wav_tensor.squeeze().detach().cpu().numpy().astype(np.float32)
                arr = _trim_silence(arr, self._sample_rate)
                pieces.append(arr)
                if idx < len(sentences) - 1:
                    pieces.append(pause)
            full = np.concatenate(pieces) if len(pieces) > 1 else pieces[0]
            if self._cfg.voice_fx_enabled:
                full = _apply_micro_glitch(full, self._sample_rate)
            peak = float(np.max(np.abs(full))) if full.size else 1.0
            if peak > 0.98:
                full = full * (0.95 / peak)
            output_wav.parent.mkdir(parents=True, exist_ok=True)
            if self._cfg.voice_fx_enabled:
                raw_tmp = output_wav.with_name(f"{output_wav.stem}_raw.wav")
                sf.write(str(raw_tmp), full, self._sample_rate, subtype="PCM_16")
                try:
                    self._apply_kitt_voice_fx(raw_tmp, output_wav)
                finally:
                    if raw_tmp.exists():
                        try:
                            raw_tmp.unlink()
                        except OSError:
                            pass
            else:
                sf.write(str(output_wav), full, self._sample_rate, subtype="PCM_16")
            self._last_used = time.monotonic()
            return output_wav

    def _apply_kitt_voice_fx(self, src_wav: Path, dst_wav: Path) -> Path:
        subprocess.run(
            [
                self._ffmpeg,
                "-v",
                "error",
                "-y",
                "-i",
                str(src_wav),
                "-filter_complex",
                _KARR_FX_GRAPH if self.persona == "karr" else _KITT_FX_GRAPH,
                "-map",
                "[out]",
                "-ac",
                "1",
                "-ar",
                str(self._sample_rate),
                "-c:a",
                "pcm_s16le",
                str(dst_wav),
            ],
            check=True,
            timeout=FFMPEG_TIMEOUT_S,
            creationflags=_NO_WINDOW,
        )
        return dst_wav

    async def synthesize_wav(self, text: str, output_wav: Path | None = None) -> Path:
        target = output_wav or (Path(tempfile.gettempdir()) / f"kitt_tts_{uuid.uuid4().hex[:8]}.wav")
        return await asyncio.to_thread(self._synthesize_sync, text, target)

    def _run_ffmpeg_to_ogg(self, src: Path, dst: Path) -> Path:
        subprocess.run(
            [
                self._ffmpeg,
                "-v",
                "error",
                "-y",
                "-i",
                str(src),
                "-ac",
                "1",
                "-ar",
                "48000",
                "-c:a",
                "libopus",
                "-b:a",
                "48k",
                str(dst),
            ],
            check=True,
            timeout=FFMPEG_TIMEOUT_S,
            creationflags=_NO_WINDOW,
        )
        return dst

    def _convert_wav_to_ogg(self, wav_path: Path) -> Path:
        ogg_path = wav_path.with_suffix(".ogg")
        return self._run_ffmpeg_to_ogg(wav_path, ogg_path)

    async def synthesize_ogg(self, text: str) -> Path:
        wav_path = await self.synthesize_wav(text)
        try:
            return await asyncio.to_thread(self._convert_wav_to_ogg, wav_path)
        finally:
            if wav_path.exists():
                try:
                    wav_path.unlink()
                except OSError:
                    pass

    @property
    def is_busy(self) -> bool:
        return self._busy > 0

    @property
    def recent_speech(self) -> str:
        return " ".join(self._recent)

    def stop_playback(self) -> None:
        self._cancel_gen += 1
        self._stop_play.set()

    def _lock_for_play(self) -> asyncio.Lock:
        if self._play_lock is None:
            self._play_lock = asyncio.Lock()
        return self._play_lock

    def _play_pcm_stream(
        self,
        pcm: bytes,
        rate: int,
        on_rms: Callable[[float], None],
        on_bands: Callable[[list[float]], None] | None = None,
    ) -> bool:
        import pyaudiowpatch as pyaudio

        pa = pyaudio.PyAudio()
        stream = None
        chunk_frames = max(1, int(rate / 60))
        chunk_bytes = chunk_frames * 2
        norm = BandNormalizer()
        finished = True
        try:
            stream = pa.open(format=pyaudio.paInt16, channels=1, rate=rate, output=True)
            for offset in range(0, len(pcm), chunk_bytes):
                if self._stop_play.is_set():
                    finished = False
                    break
                block = pcm[offset : offset + chunk_bytes]
                stream.write(block)
                on_rms(compute_rms(block))
                if on_bands is not None:
                    on_bands(norm(compute_bands(block, rate)))
        finally:
            on_rms(0.0)
            if on_bands is not None:
                on_bands([0.0] * 16)
            if stream is not None:
                stream.stop_stream()
                stream.close()
            pa.terminate()
        return finished

    @staticmethod
    def _read_wav(wav_path: Path) -> tuple[bytes, int]:
        with wave.open(str(wav_path), "rb") as wf:
            return wf.readframes(wf.getnframes()), wf.getframerate()

    async def _sentence_pcm(self, sentence: str) -> tuple[bytes, int]:
        self._recent.append(sentence)
        wav_path = await self.synthesize_wav(sentence)
        try:
            return self._read_wav(wav_path)
        finally:
            if wav_path.exists():
                try:
                    wav_path.unlink()
                except OSError:
                    pass

    async def speak_desktop(self, text: str) -> None:
        await self._speak(split_sentences(text))

    async def speak_stream(self, feed: SpeechFeed) -> None:
        await self._speak(feed)

    async def _speak(self, parts: list[str] | SpeechFeed) -> None:
        if self.silent:
            if self._bus.current_state in (KittState.THINKING, KittState.SPEAKING):
                self._bus.set_state(KittState.IDLE, "")
            return
        gen = self._cancel_gen
        self._busy += 1
        started = False

        async def play(item: tuple[bytes, int]) -> None:
            nonlocal started
            pcm, rate = item
            if gen != self._cancel_gen:
                return
            if not started:
                started = True
                self._stop_play.clear()
                self._bus.set_state(KittState.SPEAKING, "desktop_tts")
            await asyncio.to_thread(
                self._play_pcm_stream, pcm, rate, self._bus.emit_amplitude, self._bus.emit_spectrum
            )

        try:
            if not parts:
                return
            async with self._lock_for_play():
                if gen != self._cancel_gen:
                    return
                await pipelined(parts, self._sentence_pcm, play, lambda: gen != self._cancel_gen)
        finally:
            if started:
                self._bus.emit_amplitude(0.0)
                if self._bus.current_state == KittState.SPEAKING:
                    self._bus.set_state(KittState.IDLE, "")
            self._busy -= 1

    def _warm_sync(self) -> None:
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._ensure_model()
        finally:
            self._lock.release()

    async def warm_up(self) -> None:
        if self._model is not None:
            self._last_used = time.monotonic()
            return
        try:
            await asyncio.to_thread(self._warm_sync)
        except Exception:
            pass

    def _ack_path(self, phrase: str) -> Path:
        key = f"{phrase}|{self._cfg.voice_ref_path}|{self._cfg.voice_fx_enabled}|{self.persona}"
        digest = hashlib.sha1(key.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
        return self._ack_dir / f"ack_{digest}.wav"

    async def play_turbo(self) -> None:
        if self.silent:
            return
        gen = self._cancel_gen
        self._busy += 1
        try:
            pcm = await asyncio.to_thread(turbo_whoosh, self._sample_rate)
            async with self._lock_for_play():
                if gen != self._cancel_gen:
                    return
                self._stop_play.clear()
                await asyncio.to_thread(
                    self._play_pcm_stream, pcm, self._sample_rate, self._bus.emit_amplitude, self._bus.emit_spectrum
                )
        finally:
            self._busy -= 1

    async def _play_cached(self, phrase: str) -> None:
        if self.silent:
            return
        gen = self._cancel_gen
        self._busy += 1
        self._recent.append(phrase)
        try:
            path = self._ack_path(phrase)
            if not path.exists():
                tmp = path.with_name(f"{path.stem}_{uuid.uuid4().hex[:6]}.tmp.wav")
                await self.synthesize_wav(phrase, tmp)
                tmp.replace(path)
            pcm, rate = await asyncio.to_thread(self._read_wav, path)
            async with self._lock_for_play():
                if gen != self._cancel_gen:
                    return
                self._stop_play.clear()
                await asyncio.to_thread(self._play_pcm_stream, pcm, rate, lambda _v: None)
        finally:
            self._busy -= 1

    async def play_ack(self) -> None:
        await self._play_cached(fill(t(random.choice(ACK_PHRASES))))

    def wait_phrase(self, index: int) -> str:
        group = WAIT_PHRASES[min(index, len(WAIT_PHRASES) - 1)]
        return fill(t(random.choice(group)))

    async def play_wait(self, index: int, phrase: str | None = None) -> str:
        phrase = phrase or self.wait_phrase(index)
        await self._play_cached(phrase)
        return phrase
