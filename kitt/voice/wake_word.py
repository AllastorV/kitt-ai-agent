from __future__ import annotations

import logging
import queue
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
BARGE_RMS = 0.06
ECHO_OVERLAP = 0.6
_STOP_RE = re.compile(r"^(dur|durdur|sus|yeter|kes|tamam yeter|stop|enough|quiet|be quiet|shut up)$")
END_SILENCE_S = 0.6
MAX_PHRASE_S = 2.5
MIN_PHRASE_S = 0.25


def split_wake(text: str) -> tuple[str, str]:
    cleaned = " ".join(re.sub(r"[^\w\s]", " ", fold(text)).split())
    match = _WAKE_RE.search(cleaned)
    if not match:
        return "", ""
    persona = "karr" if match.group(1) == "karr" else "kitt"
    words = text.split()
    folded = [" ".join(re.sub(r"[^\w\s]", " ", fold(w)).split()) for w in words]
    head = len(cleaned[: match.end()].split())
    taken, idx = 0, 0
    while idx < len(words) and taken < head:
        taken += len(folded[idx].split())
        idx += 1
    rest = " ".join(words[idx:]).strip(" ,.!?;:")
    return persona, rest


def contains_wake_word(text: str) -> str:
    return split_wake(text)[0]


def _words(text: str) -> list[str]:
    return re.sub(r"[^\w\s]", " ", fold(text)).split()


def is_stop_command(command: str) -> bool:
    return bool(_STOP_RE.match(" ".join(_words(command))))


def is_echo(heard: str, spoken: str) -> bool:
    said = set(_words(spoken))
    if not said:
        return False
    words = [w for w in _words(heard) if not _WAKE_RE.fullmatch(w)]
    if not words:
        return any(_WAKE_RE.fullmatch(w) for w in said)
    meaningful = [w for w in words if len(w) >= 3] or words
    hits = sum(1 for w in meaningful if w in said)
    return hits / len(meaningful) >= ECHO_OVERLAP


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
        self.cut_by_length = False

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
            self.cut_by_length = self._quiet < END_SILENCE_S
            self._chunks, self._voiced, self._quiet, self._length = [], 0.0, 0.0, 0.0
            return phrase if voiced >= MIN_PHRASE_S else None
        return None


class WakeWordListener:
    def __init__(
        self,
        transcribe: Callable[[Path], str],
        on_wake: Callable[[str, str], None],
        is_paused: Callable[[], bool] = lambda: False,
        frames: Callable[[threading.Event], Iterator[bytes]] = _mic_frames,
        is_speaking: Callable[[], bool] = lambda: False,
        echo: Callable[[], str] = lambda: "",
    ) -> None:
        self._transcribe = transcribe
        self._on_wake = on_wake
        self._is_paused = is_paused
        self._is_speaking = is_speaking
        self._echo = echo
        self._frames = frames
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self._jobs: queue.Queue = queue.Queue(maxsize=1)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._jobs = queue.Queue(maxsize=1)
        self._worker = threading.Thread(target=self._work, daemon=True, name="kitt-wake-stt")
        self._worker.start()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="kitt-wake")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._offer(None)
        for thread in (self._thread, self._worker):
            if thread is not None:
                thread.join(timeout=2.0)
        self._thread = None
        self._worker = None

    def check_phrase(self, chunks: list[bytes]) -> tuple[str, str]:
        return split_wake(self._hear(chunks))

    def _hear(self, chunks: list[bytes]) -> str:
        path = _write_wav(chunks)
        try:
            return self._transcribe(path) or ""
        finally:
            path.unlink(missing_ok=True)

    def _offer(self, job) -> bool:
        try:
            self._jobs.put_nowait(job)
            return True
        except queue.Full:
            if job is None:
                try:
                    self._jobs.get_nowait()
                except queue.Empty:
                    pass
                self._jobs.put_nowait(None)
            return False

    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None or self._stop.is_set():
                return
            phrase, complete, speaking = job
            if self._is_paused():
                continue
            try:
                heard = self._hear(phrase)
            except Exception as exc:
                _LOG.warning("wake_transcribe_failed err=%s", exc)
                continue
            persona, command = split_wake(heard)
            if not persona or self._is_paused():
                continue
            if speaking and is_echo(heard, self._echo()):
                _LOG.info("wake_echo_ignored")
                continue
            self._on_wake(persona, command if complete else "")

    def _loop(self) -> None:
        speaking = False
        seg = PhraseSegmenter()
        try:
            for chunk in self._frames(self._stop):
                if self._stop.is_set():
                    break
                if self._is_paused():
                    seg = PhraseSegmenter(BARGE_RMS if speaking else SPEECH_RMS)
                    continue
                now = bool(self._is_speaking())
                if now != speaking:
                    speaking = now
                    seg = PhraseSegmenter(BARGE_RMS if speaking else SPEECH_RMS)
                phrase = seg.feed(chunk)
                if phrase is not None:
                    self._offer((phrase, not seg.cut_by_length, speaking))
        except Exception as exc:
            _LOG.warning("wake_listener_failed err=%r", exc)
        finally:
            try:
                self._jobs.put(None, timeout=5.0)
            except queue.Full:
                pass
