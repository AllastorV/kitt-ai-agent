from __future__ import annotations

import math

from kitt.core.events import KittState

BREATH_HZ = {
    KittState.IDLE: 0.22,
    KittState.THINKING: 1.1,
    KittState.SEARCHING: 1.4,
    KittState.WORKING: 0.9,
    KittState.APPROVAL_WAIT: 0.6,
}
VOICE_STATES = frozenset({KittState.SPEAKING, KittState.LISTENING})
GAZE_RANGE_PX = 900.0
GAZE_DEADZONE_PX = 40.0


def gaze_target(dx: float, dy: float, radius: float) -> tuple[float, float]:
    dist = math.hypot(dx, dy)
    if dist <= max(GAZE_DEADZONE_PX, radius * 0.5) or dist > GAZE_RANGE_PX * 2.0:
        return 0.0, 0.0
    strength = min(1.0, (dist - GAZE_DEADZONE_PX) / GAZE_RANGE_PX)
    if dist > GAZE_RANGE_PX:
        strength *= max(0.0, 2.0 - dist / GAZE_RANGE_PX)
    return dx / dist * strength, -dy / dist * strength


class OrbMotion:
    def __init__(self) -> None:
        self.pulse = 0.0
        self.gaze = (0.0, 0.0)
        self._phase = 0.0

    def step(self, dt: float, state: KittState, amp: float, cursor: tuple[float, float] | None, radius: float) -> None:
        dt = max(0.0, min(0.1, dt))
        if state in VOICE_STATES:
            target = min(1.0, amp * 1.6)
            rate = 18.0 if target > self.pulse else 7.0
        else:
            self._phase = (self._phase + dt * BREATH_HZ.get(state, 0.3) * math.tau) % math.tau
            depth = 0.55 if state in (KittState.THINKING, KittState.SEARCHING) else 0.3
            target = depth * (0.5 + 0.5 * math.sin(self._phase))
            rate = 9.0
        self.pulse += (target - self.pulse) * min(1.0, rate * dt)
        gx, gy = (0.0, 0.0) if cursor is None or state == KittState.SPEAKING else gaze_target(cursor[0], cursor[1], radius)
        k = min(1.0, 6.0 * dt)
        self.gaze = (self.gaze[0] + (gx - self.gaze[0]) * k, self.gaze[1] + (gy - self.gaze[1]) * k)
