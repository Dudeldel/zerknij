"""How long the event loop stood still while a coroutine ran (a blocking call shows up here)."""

import asyncio
import time
from collections.abc import Awaitable

TICK_S = 0.02


async def run_with_loop_gap[T](awaitable: Awaitable[T]) -> tuple[T, float]:
    """The result of `awaitable` and the longest gap between the ticks of a 20 ms ticker."""
    gaps: list[float] = []

    async def ticker() -> None:
        last = time.monotonic()
        while True:
            await asyncio.sleep(TICK_S)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    task = asyncio.create_task(ticker())
    await asyncio.sleep(TICK_S * 2)
    try:
        result = await awaitable
        await asyncio.sleep(TICK_S * 2)
    finally:
        task.cancel()
    return result, max(gaps)
