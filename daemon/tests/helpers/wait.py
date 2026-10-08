"""Czekanie na warunek w testach asynchronicznych."""

import asyncio
from collections.abc import Callable


async def wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError(f"Warunek niespełniony w ciągu {timeout} s")
        await asyncio.sleep(0.005)
