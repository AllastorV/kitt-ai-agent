from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

_LOG = logging.getLogger("kitt.waiting")

CUE_DELAYS = (6.0, 15.0, 30.0)


async def waiting_cues(
    work: asyncio.Future,
    play: Callable[[int], Awaitable[None]],
    delays: tuple[float, ...] = CUE_DELAYS,
    allowed: Callable[[], bool] = lambda: True,
    clock: Callable[[], float] | None = None,
) -> int:
    loop = asyncio.get_running_loop()
    clock = clock or loop.time
    start = clock()
    played = 0
    for index, delay in enumerate(delays):
        remaining = delay - (clock() - start)
        if remaining > 0:
            await asyncio.wait({work}, timeout=remaining)
        if work.done():
            return played
        if not allowed():
            continue
        try:
            await play(index)
            played += 1
        except Exception as exc:
            _LOG.warning("waiting_cue_failed err=%s", exc)
    return played


_END = object()


async def pipelined(
    items: list,
    make: Callable[[object], Awaitable[object]],
    play: Callable[[object], Awaitable[None]],
    stopped: Callable[[], bool] = lambda: False,
) -> int:
    queue: asyncio.Queue = asyncio.Queue()

    async def producer() -> None:
        try:
            for item in items:
                if stopped():
                    break
                await queue.put(await make(item))
        finally:
            queue.put_nowait(_END)

    task = asyncio.create_task(producer())
    played = 0
    try:
        while True:
            got = await queue.get()
            if got is _END:
                break
            if stopped():
                continue
            await play(got)
            played += 1
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    await task
    return played
