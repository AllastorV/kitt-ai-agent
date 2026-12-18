from __future__ import annotations

import array
import logging
import math
import tempfile
import threading
import uuid
import wave
from pathlib import Path
from typing import Callable

from kitt.voice.vad import analyse_vad

_LOG = logging.getLogger("kitt.audio")

RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
CHUNK_FRAMES = 1024
MAX_RECORD_S = 300.0
SILENCE_STOP_S = 5.0
WAKE_SILENCE_S = 1.4
SPEECH_RMS_MIN = 0.008


def compute_rms(pcm_s16: bytes) -> float:
    if not pcm_s16:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm_s16[: len(pcm_s16) - (len(pcm_s16) % 2)])
    if not samples:
        return 0.0
    sq_sum = sum(s * s for s in samples)
    rms = math.sqrt(sq_sum / len(samples)) / 32768.0
    return max(0.0, min(1.0, rms))


def compute_bands(pcm_s16: bytes, rate: int, n_bands: int = 16, f_lo: float = 90.0, f_hi: float = 6000.0) -> list[float]:
    import numpy as np

    samples = np.frombuffer(pcm_s16[: len(pcm_s16) - (len(pcm_s16) % 2)], dtype=np.int16)
    if samples.size < 32:
        return [0.0] * n_bands
    windowed = samples.astype(np.float32) / 32768.0 * np.hanning(samples.size).astype(np.float32)
    mag = np.abs(np.fft.rfft(windowed))
    freqs = np.fft.rfftfreq(samples.size, 1.0 / rate)
    edges = np.geomspace(f_lo, min(f_hi, rate / 2.0 - 1.0), n_bands + 1)
    out: list[float] = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        sel = mag[(freqs >= lo) & (freqs < hi)]
        out.append(float(np.sqrt(np.mean(sel * sel))) if sel.size else 0.0)
    return out


class BandNormalizer:
    def __init__(self, decay: float = 0.996, floor: float = 1e-3) -> None:
        self._peak = floor
        self._decay = decay
        self._floor = floor

    def __call__(self, bands: list[float]) -> list[float]:
        top = max(bands) if bands else 0.0
        self._peak = max(self._floor, self._peak * self._decay, top)
        scale = max(self._floor, top, self._peak * 0.35)
        return [min(1.0, (b / scale) ** 0.7) for b in bands]


class Downsampler:
    def __init__(self, rate: int, channels: int) -> None:
        self._channels = max(1, int(channels))
        self._step = float(rate) / float(RATE)
        self._pos = 0.0
        self._prev = 0

    def process(self, raw_pcm: bytes) -> bytes:
        src = array.array("h")
        src.frombytes(raw_pcm[: len(raw_pcm) - (len(raw_pcm) % 2)])
        if self._channels > 1:
            mono = array.array(
                "h",
                (
                    int(sum(src[i : i + self._channels]) / self._channels)
                    for i in range(0, len(src) - (len(src) % self._channels), self._channels)
                ),
            )
        else:
            mono = src
        if not mono:
            return b""
        if abs(self._step - 1.0) < 1e-6:
            self._prev = mono[-1]
            return mono.tobytes()
        out = array.array("h")
        pos = self._pos
        n = len(mono)
        while pos < n:
            idx = int(pos)
            frac = pos - idx
            s0 = self._prev if idx == 0 else mono[idx - 1]
            s1 = mono[idx]
            val = int(s0 + (s1 - s0) * frac)
            out.append(max(-32768, min(32767, val)))
            pos += self._step
        self._pos = pos - n
        self._prev = mono[-1]
        return out.tobytes()


SILENT_RMS = 1e-4


class MicRecorder:
    def __init__(
        self,
        on_amplitude: Callable[[float], None] | None = None,
        on_silence: Callable[[], None] | None = None,
        silence_s: float = SILENCE_STOP_S,
    ) -> None:
        self._on_amplitude = on_amplitude
        self.on_silence = on_silence
        self.silence_s = silence_s
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._chunks: list[bytes] = []
        self._bytes = 0
        self._rms_history: list[float] = []
        self._chunk_seconds = CHUNK_FRAMES / float(RATE)
        self.silent = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._chunks = []
        self._bytes = 0
        self._rms_history = []
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._record_loop, daemon=True)
        self._thread.start()

    def _record_loop(self) -> None:
        import pyaudiowpatch as pyaudio

        pa = pyaudio.PyAudio()
        stream = None
        try:
            dev = pa.get_default_input_device_info()
            rate = int(dev["defaultSampleRate"])
            ch = max(1, min(2, int(dev["maxInputChannels"])))
            ds = Downsampler(rate=rate, channels=ch)
            self._chunk_seconds = CHUNK_FRAMES / float(rate)
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=ch,
                rate=rate,
                input=True,
                input_device_index=int(dev["index"]),
                frames_per_buffer=CHUNK_FRAMES,
            )
            while not self._stop_event.is_set():
                data = stream.read(CHUNK_FRAMES, exception_on_overflow=False)
                mono_16k = ds.process(data)
                if mono_16k:
                    self._chunks.append(mono_16k)
                    self._bytes += len(mono_16k)
                    if self._bytes >= MAX_RECORD_S * RATE * SAMPLE_WIDTH:
                        self._stop_event.set()
                    rms = compute_rms(mono_16k)
                    self._rms_history.append(rms)
                    if self._silence_reached():
                        self._stop_event.set()
                        if self.on_silence is not None:
                            threading.Thread(target=self.on_silence, daemon=True).start()
                    if self._on_amplitude:
                        self._on_amplitude(min(1.0, rms * 5.5))
        except Exception as exc:
            _LOG.warning("mic_record_failed err=%r", exc)
            self._chunks = []
        finally:
            if stream is not None:
                stream.stop_stream()
                stream.close()
            pa.terminate()
            if self._on_amplitude:
                self._on_amplitude(0.0)

    def _silence_reached(self) -> bool:
        if self.silence_s <= 0:
            return False
        window = int(self.silence_s / self._chunk_seconds)
        hist = self._rms_history
        if len(hist) < window:
            return False
        floor = sorted(hist)[len(hist) // 10]
        threshold = max(SPEECH_RMS_MIN, floor * 4.0)
        return max(hist[-window:]) < threshold

    def stop(self) -> Path | None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.silent = len(self._rms_history) >= 5 and max(self._rms_history) < SILENT_RMS
        if not self._chunks or not analyse_vad(self._rms_history, self._chunk_seconds):
            return None
        tmp = Path(tempfile.gettempdir()) / f"kitt_mic_{uuid.uuid4().hex[:8]}.wav"
        with wave.open(str(tmp), "wb") as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(SAMPLE_WIDTH)
            wf.setframerate(RATE)
            wf.writeframes(b"".join(self._chunks))
        return tmp
