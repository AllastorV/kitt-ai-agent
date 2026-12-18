from __future__ import annotations

GLIDE_MS = 220
POINTER_HOLD_MS = 1200

Screen = tuple[float, float, float, float, float]


def native_to_logical(x: float, y: float, screens: list[Screen]) -> tuple[float, float]:
    for left, top, width, height, ratio in screens:
        ratio = ratio or 1.0
        if left <= x < left + width * ratio and top <= y < top + height * ratio:
            return left + (x - left) / ratio, top + (y - top) / ratio
    if screens:
        left, top, _, _, ratio = screens[0]
        ratio = ratio or 1.0
        return left + (x - left) / ratio, top + (y - top) / ratio
    return float(x), float(y)


def rect_to_logical(rect: tuple[int, int, int, int], screens: list[Screen]) -> tuple[float, float, float, float]:
    left, top = native_to_logical(rect[0], rect[1], screens)
    right, bottom = native_to_logical(rect[2], rect[3], screens)
    return left, top, max(right, left + 1), max(bottom, top + 1)


def ease_out(progress: float) -> float:
    progress = min(1.0, max(0.0, progress))
    return 1 - (1 - progress) ** 3


def glide(start: tuple[float, float], end: tuple[float, float], progress: float) -> tuple[float, float]:
    k = ease_out(progress)
    return start[0] + (end[0] - start[0]) * k, start[1] + (end[1] - start[1]) * k


def badge_box(rect: tuple[float, float, float, float], size: float = 20.0) -> tuple[float, float, float, float]:
    left, top = rect[0], rect[1]
    return left - 2, top - 2, size, size
