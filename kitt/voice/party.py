from __future__ import annotations

import logging
import threading
from typing import Callable

from kitt.voice.audio import RATE, BandNormalizer, Downsampler, compute_bands, compute_rms

_LOG = logging.getLogger("kitt.party")


class PartyAnalyzer:
    def __init__(
        self,
        on_amplitude: Callable[[float], None],
        on_bands: Callable[[list[float]], None],
        is_paused: Callable[[], bool] = lambda: False,
        gain: float = 3.2,
    ) -> None:
        self._on_amplitude = on_amplitude
        self._on_bands = on_bands
        self._is_paused = is_paused
        self._gain = gain
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._norm = BandNormalizer()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self._on_amplitude(0.0)
        self._on_bands([0.0] * 16)

    def feed(self, mono_pcm: bytes) -> None:
        if not mono_pcm or self._is_paused():
            return
        self._on_amplitude(min(1.0, compute_rms(mono_pcm) * self._gain))
        self._on_bands(self._norm(compute_bands(mono_pcm, RATE)))

    def _loop(self) -> None:
        import pyaudiowpatch as pyaudio

        pa = pyaudio.PyAudio()
        stream = None
        try:
            dev = pa.get_default_wasapi_loopback()
            rate = int(dev["defaultSampleRate"])
            ch = max(1, int(dev["maxInputChannels"]))
            frames = max(256, rate // 60)
            ds = Downsampler(rate=rate, channels=ch)
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=ch,
                rate=rate,
                input=True,
                input_device_index=int(dev["index"]),
                frames_per_buffer=frames,
            )
            while not self._stop.is_set():
                self.feed(ds.process(stream.read(frames, exception_on_overflow=False)))
        except Exception as exc:
            _LOG.warning("party_loopback_failed err=%s", exc)
        finally:
            if stream is not None:
                stream.stop_stream()
                stream.close()
            pa.terminate()
