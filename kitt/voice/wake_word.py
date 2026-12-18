from __future__ import annotations

import logging
import re
import tempfile
import threading
import uuid
import wave
from pathlib import Path
from typing import Callable, Iterator

from kitt.core.windows import fold
from kitt.voice.audio import CHUNK_FRAMES, RATE, SAMPLE_WIDTH, Downsampler, compute_rms

_LOG = logging.getLogger("kitt.wake")
_WAKE_RE = re.compile(r"\b(kitt|kit|k i t t|karr)\b")
SPEECH_RMS = 0.02
END_SILENCE_S = 0.6
MAX_PHRASE_S = 2.5
MIN_PHRASE_S = 0.25


def contains_wake_word(text: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", fold(text))
    match = _WAKE_RE.search(" ".join(cleaned.split()))
    if not match:
        return ""
    return "karr" if match.group(1) == "karr" else "kitt"


def _mic_frames(stop: threading.Event) -> Iterator[bytes]:
    import pyaudiowpatch as pyaudio

    pa = pyaudio.PyAudio()
    stream = None
    try:
        dev = pa.get_default_input_device_info()
        rate = int(dev["defaultSampleRate"])
        ch = max(1, min(2, int(dev["maxInputChannels"])))
        ds = Downsampler(rate=rate, channels=ch)
        stream = pa.open(
            format=pyaudio.paInt16, channels=ch, rate=rate, input=True,
            input_device_index=int(dev["index"]), frames_per_buffer=CHUNK_FRAMES,
        )
        while not stop.is_set():
            data = ds.process(stream.read(CHUNK_FRAMES, exception_on_overflow=False))
            if data:
                yield data
    finally:
        if stream is not None:
            stream.stop_stream()
            stream.close()
        pa.terminate()


def _write_wav(chunks: list[bytes]) -> Path:
    tmp = Path(tempfile.gettempdir()) / f"kitt_wake_{uuid.uuid4().hex[:8]}.wav"
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(RATE)
        wf.writeframes(b"".join(chunks))
    return tmp


class PhraseSegmenter:
    def __init__(self, threshold: float = SPEECH_RMS) -> None:
        self._threshold = threshold
        self._chunks: list[bytes] = []
        self._voiced = 0.0
        self._quiet = 0.0
        self._length = 0.0

    def feed(self, chunk: bytes) -> list[bytes] | None:
        seconds = len(chunk) / float(RATE * SAMPLE_WIDTH)
        loud = compute_rms(chunk) >= self._threshold
        if not self._chunks and not loud:
            return None
        self._chunks.append(chunk)
        self._length += seconds
        if loud:
            self._voiced += seconds
            self._quiet = 0.0
        else:
            self._quiet += seconds
        if self._quiet >= END_SILENCE_S or self._length >= MAX_PHRASE_S:
            phrase, voiced = self._chunks, self._voiced
            self._chunks, self._voiced, self._quiet, self._length = [], 0.0, 0.0, 0.0
            return phrase if voiced >= MIN_PHRASE_S else None
        return None


class WakeWordListener:
    def __init__(
        self,
        transcribe: Callable[[Path], str],
        on_wake: Callable[[str], None],
        is_paused: Callable[[], bool] = lambda: False,
        frames: Callable[[threading.Event], Iterator[bytes]] = _mic_frames,
    ) -> None:
        self._transcribe = transcribe
        self._on_wake = on_wake
        self._is_paused = is_paused
        self._frames = frames
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="kitt-wake")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._thread = None

    def check_phrase(self, chunks: list[bytes]) -> str:
        path = _write_wav(chunks)
        try:
            return contains_wake_word(self._transcribe(path) or "")
        finally:
            path.unlink(missing_ok=True)

    def _loop(self) -> None:
        seg = PhraseSegmenter()
        try:
            for chunk in self._frames(self._stop):
                if self._stop.is_set():
                    break
                if self._is_paused():
                    seg = PhraseSegmenter()
                    continue
                phrase = seg.feed(chunk)
                if phrase is None:
                    continue
                try:
                    persona = self.check_phrase(phrase)
                except Exception as exc:
                    _LOG.warning("wake_transcribe_failed err=%s", exc)
                    continue
                if persona:
                    self._on_wake(persona)
        except Exception as exc:
            _LOG.warning("wake_listener_failed err=%r", exc)
