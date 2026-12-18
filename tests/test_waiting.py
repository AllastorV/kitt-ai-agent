import asyncio

import pytest

from kitt.core.waiting import pipelined, waiting_cues


def test_no_cue_when_work_is_quick():
    async def run():
        played = []

        async def work():
            await asyncio.sleep(0.01)

        task = asyncio.create_task(work())

        async def play(i):
            played.append(i)

        n = await waiting_cues(task, play, delays=(0.05, 0.1))
        await task
        return n, played

    assert asyncio.run(run()) == (0, [])


def test_cues_play_in_order_until_work_ends():
    async def run():
        played = []
        done = asyncio.Event()

        async def work():
            await done.wait()

        task = asyncio.create_task(work())

        async def play(i):
            played.append(i)
            if i == 1:
                done.set()

        n = await waiting_cues(task, play, delays=(0.01, 0.02, 0.5))
        await task
        return n, played

    assert asyncio.run(run()) == (2, [0, 1])


def test_cue_skipped_while_not_allowed_and_errors_ignored():
    async def run():
        played = []

        async def work():
            await asyncio.sleep(0.08)

        task = asyncio.create_task(work())
        allow = iter([False, True])

        async def play(i):
            played.append(i)
            raise RuntimeError("audio")

        n = await waiting_cues(task, play, delays=(0.01, 0.02, 0.5), allowed=lambda: next(allow, True))
        await task
        return n, played

    assert asyncio.run(run()) == (0, [1])


def test_pipelined_plays_in_order_while_next_is_made():
    log = []

    async def make(item):
        log.append(f"make{item}")
        await asyncio.sleep(0)
        return item

    async def play(item):
        log.append(f"play{item}")
        await asyncio.sleep(0.01)

    played = asyncio.run(pipelined([1, 2, 3], make, play))
    assert played == 3
    assert [x for x in log if x.startswith("play")] == ["play1", "play2", "play3"]
    assert log.index("make2") < log.index("play2")


def test_pipelined_stops_and_skips_rest():
    made = []
    flag = {"stop": False}

    async def make(item):
        made.append(item)
        return item

    async def play(item):
        flag["stop"] = True

    played = asyncio.run(pipelined([1, 2, 3, 4], make, play, stopped=lambda: flag["stop"]))
    assert played == 1


def test_pipelined_propagates_make_error():
    async def make(item):
        if item == 2:
            raise RuntimeError("boom")
        return item

    async def play(item):
        pass

    with pytest.raises(RuntimeError):
        asyncio.run(pipelined([1, 2, 3], make, play))


def test_pipelined_play_error_does_not_hang():
    async def make(item):
        return item

    async def play(item):
        raise ValueError("bad")

    with pytest.raises(ValueError):
        asyncio.run(asyncio.wait_for(pipelined(list(range(10)), make, play), 2))
