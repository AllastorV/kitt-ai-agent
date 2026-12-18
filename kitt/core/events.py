from __future__ import annotations

import logging
import threading
from enum import Enum
from typing import Callable


class KittState(Enum):
    BOOT = "boot"
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SEARCHING = "searching"
    WORKING = "working"
    SPEAKING = "speaking"
    APPROVAL_WAIT = "approval_wait"
    ERROR = "error"


ERROR_HOLD_S = 5.0
_LOG = logging.getLogger("kitt.events")


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._serial = 0
        self._state = KittState.IDLE
        self._detail = ""
        self._state_subscribers: list[Callable[[KittState, str], None]] = []
        self._amplitude_subscribers: list[Callable[[float], None]] = []
        self._spectrum_subscribers: list[Callable[[list[float]], None]] = []
        self._mode_subscribers: list[Callable[[str, float], None]] = []
        self._modes: dict[str, float] = {}

    @property
    def current_state(self) -> KittState:
        with self._lock:
            return self._state

    def subscribe_state(self, callback: Callable[[KittState, str], None]) -> None:
        with self._lock:
            self._state_subscribers.append(callback)

    def subscribe_amplitude(self, callback: Callable[[float], None]) -> None:
        with self._lock:
            self._amplitude_subscribers.append(callback)

    def subscribe_spectrum(self, callback: Callable[[list[float]], None]) -> None:
        with self._lock:
            self._spectrum_subscribers.append(callback)

    def emit_spectrum(self, bands: list[float]) -> None:
        clamped = [max(0.0, min(1.0, float(b))) for b in bands]
        with self._lock:
            listeners = list(self._spectrum_subscribers)
        for listener in listeners:
            try:
                listener(clamped)
            except Exception:
                pass

    def subscribe_mode(self, callback: Callable[[str, float], None]) -> None:
        with self._lock:
            self._mode_subscribers.append(callback)

    def mode(self, name: str) -> float:
        with self._lock:
            return self._modes.get(name, 0.0)

    def set_mode(self, name: str, value: float) -> None:
        with self._lock:
            self._modes[name] = float(value)
            listeners = list(self._mode_subscribers)
        for listener in listeners:
            try:
                listener(name, float(value))
            except Exception:
                pass

    def wake(self, detail: str = "") -> None:
        if self.current_state in (KittState.IDLE, KittState.ERROR):
            self.set_state(KittState.BOOT, detail)

    def set_state(self, state: KittState, detail: str = "") -> None:
        with self._lock:
            self._state = state
            self._detail = detail
            self._serial += 1
            serial = self._serial
            listeners = list(self._state_subscribers)
        if state == KittState.ERROR:
            _LOG.warning("state_error detail=%s", detail[:300])
            timer = threading.Timer(ERROR_HOLD_S, self._clear_error, args=(serial,))
            timer.daemon = True
            timer.start()
        for listener in listeners:
            try:
                listener(state, detail)
            except Exception:
                pass

    def _clear_error(self, serial: int) -> None:
        with self._lock:
            stale = self._serial == serial and self._state == KittState.ERROR
        if stale:
            self.set_state(KittState.IDLE, "")

    def emit_amplitude(self, rms: float) -> None:
        clamped = max(0.0, min(1.0, float(rms)))
        with self._lock:
            listeners = list(self._amplitude_subscribers)
        for listener in listeners:
            try:
                listener(clamped)
            except Exception:
                pass
