from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

REGION_RADIUS = 120
CHANGE_LEVEL = 24
CHANGE_SHARE = 0.004
SETTLE_S = 1.0
POLL_S = 0.15


def region_around(x: int, y: int, radius: int = REGION_RADIUS) -> tuple[int, int, int, int]:
    return x - radius, y - radius, x + radius, y + radius


def changed(before, after, level: int = CHANGE_LEVEL, share: float = CHANGE_SHARE) -> bool:
    from PIL import ImageChops

    if before is None or after is None:
        return True
    if before.size != after.size:
        return True
    diff = ImageChops.difference(before.convert("L"), after.convert("L"))
    hist = diff.histogram()
    moved = sum(hist[level:])
    total = before.size[0] * before.size[1]
    return total > 0 and moved / total >= share


def grab_region(box: tuple[int, int, int, int]):
    from PIL import ImageGrab

    return ImageGrab.grab(bbox=box, all_screens=True)


class ClickCheck:
    def __init__(
        self,
        grab: Callable[[tuple[int, int, int, int]], object] = grab_region,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        settle: float = SETTLE_S,
    ) -> None:
        self._grab = grab
        self._sleep = sleep
        self._clock = clock
        self._settle = settle

    async def snap(self, x: int, y: int):
        try:
            return await asyncio.to_thread(self._grab, region_around(x, y))
        except Exception:
            return None

    async def saw_change(self, before, x: int, y: int) -> bool:
        if before is None:
            return True
        start = self._clock()
        while True:
            await self._sleep(POLL_S)
            after = await self.snap(x, y)
            if after is None or changed(before, after):
                return True
            if self._clock() - start >= self._settle:
                return False
