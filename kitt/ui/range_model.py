from __future__ import annotations


class RangeModel:
    def __init__(self, minimum: int = 0, maximum: int = 100, low: int = 0, high: int = 100) -> None:
        self.minimum = int(minimum)
        self.maximum = max(int(maximum), self.minimum + 1)
        self.low = self.minimum
        self.high = self.maximum
        self.set_values(low, high)

    def _clamp(self, value: float) -> int:
        return int(max(self.minimum, min(self.maximum, round(value))))

    def set_values(self, low: float, high: float) -> tuple[int, int]:
        lo, hi = self._clamp(low), self._clamp(high)
        if lo > hi:
            lo, hi = hi, lo
        self.low, self.high = lo, hi
        return lo, hi

    def to_pos(self, value: float, start: float, end: float) -> float:
        span = self.maximum - self.minimum
        return start + (end - start) * (value - self.minimum) / span

    def to_value(self, pos: float, start: float, end: float) -> int:
        if end <= start:
            return self.minimum
        ratio = (pos - start) / (end - start)
        return self._clamp(self.minimum + ratio * (self.maximum - self.minimum))

    def pick(self, pos: float, start: float, end: float) -> str:
        lo = self.to_pos(self.low, start, end)
        hi = self.to_pos(self.high, start, end)
        if abs(pos - lo) == abs(pos - hi):
            return "low" if pos <= lo else "high"
        return "low" if abs(pos - lo) < abs(pos - hi) else "high"

    def move(self, handle: str, value: float) -> tuple[int, int]:
        v = self._clamp(value)
        if handle == "low":
            self.low = min(v, self.high)
        else:
            self.high = max(v, self.low)
        return self.low, self.high

    def step(self, handle: str, delta: int) -> tuple[int, int]:
        return self.move(handle, (self.low if handle == "low" else self.high) + delta)
