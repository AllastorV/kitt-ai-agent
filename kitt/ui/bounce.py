from __future__ import annotations

import math


class Bouncer:
    def __init__(self, speed: float = 170.0, angle_deg: float = 37.0) -> None:
        self.speed = speed
        rad = math.radians(angle_deg)
        self.vx = math.cos(rad) * speed
        self.vy = math.sin(rad) * speed
        self.x = 0.0
        self.y = 0.0
        self.bounces = 0

    def reset(self, x: float, y: float) -> None:
        self.x = float(x)
        self.y = float(y)
        self.bounces = 0

    def step(self, dt: float, size: tuple[float, float], bounds: tuple[float, float, float, float]) -> tuple[int, int, bool]:
        w, h = size
        left, top, right, bottom = bounds
        max_x = max(left, right - w)
        max_y = max(top, bottom - h)
        self.x += self.vx * dt
        self.y += self.vy * dt
        hit = False
        if self.x <= left:
            self.x = left + (left - self.x)
            self.vx = abs(self.vx)
            hit = True
        elif self.x >= max_x:
            self.x = max_x - (self.x - max_x)
            self.vx = -abs(self.vx)
            hit = True
        if self.y <= top:
            self.y = top + (top - self.y)
            self.vy = abs(self.vy)
            hit = True
        elif self.y >= max_y:
            self.y = max_y - (self.y - max_y)
            self.vy = -abs(self.vy)
            hit = True
        self.x = min(max(self.x, left), max_x)
        self.y = min(max(self.y, top), max_y)
        if hit:
            self.bounces += 1
        return round(self.x), round(self.y), hit
