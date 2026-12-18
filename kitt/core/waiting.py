from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterable, Awaitable, Callable, Iterable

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


class SpeechFeed:
    def __init__(self) -> None:
        self._queue: asyncio.Queue = asyncio.Queue()
        self._parts: list[str] = []
        self._closed = False

    @property
    def started(self) -> bool:
        return bool(self._parts)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def text(self) -> str:
        return " ".join(self._parts)

    def push(self, text: str) -> bool:
        cleaned = " ".join(text.split())
        if self._closed or not cleaned:
            return False
        self._parts.append(cleaned)
        self._queue.put_nowait(cleaned)
        return True

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._queue.put_nowait(_END)

    def __aiter__(self) -> "SpeechFeed":
        return self

    async def __anext__(self) -> str:
        got = await self._queue.get()
        if got is _END:
            self._queue.put_nowait(_END)
            raise StopAsyncIteration
        return got


def unspoken(final: str, spoken: str) -> str | None:
    said = spoken.split()
    words = final.split()
    if words[: len(said)] != said:
        return None
    return " ".join(words[len(said) :])


async def pipelined(
    items: Iterable | AsyncIterable,
    make: Callable[[object], Awaitable[object]],
    play: Callable[[object], Awaitable[None]],
    stopped: Callable[[], bool] = lambda: False,
) -> int:
    queue: asyncio.Queue = asyncio.Queue()

    async def producer() -> None:
        try:
            if hasattr(items, "__aiter__"):
                async for item in items:
                    if stopped():
                        break
                    await queue.put(await make(item))
            else:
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
            if got is _END or stopped():
                break
            await play(got)
            played += 1
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    if not task.cancelled():
        await task
    return played
