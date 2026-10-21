"""Neutral process-group helpers (`zerknij.platform.processes`)."""

import asyncio
import os
import signal
import threading

import pytest

from tests.helpers.wait import wait_until
from zerknij.platform.processes import group_spawn_kwargs, install_stop_handlers, kill_group


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


@pytest.mark.linux_only
async def test_kill_group_kills_child_and_grandchild() -> None:
    process = await asyncio.create_subprocess_exec(
        "sh",
        "-c",
        "sleep 30 & echo $!; wait",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        **group_spawn_kwargs(),
    )
    try:
        assert process.stdout is not None
        grandchild = int(await process.stdout.readline())
        assert not _gone(grandchild)

        kill_group(process)
        await process.wait()

        assert _gone(process.pid)
        await wait_until(lambda: _gone(grandchild), timeout=2.0)
    finally:
        kill_group(process)
        await process.wait()


@pytest.mark.linux_only
async def test_kill_group_after_exit_is_harmless() -> None:
    process = await asyncio.create_subprocess_exec("true", **group_spawn_kwargs())
    await process.wait()
    kill_group(process)


@pytest.mark.linux_only
async def test_linux_stop_handlers_use_signal_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = asyncio.get_running_loop()
    registered: dict[int, object] = {}
    monkeypatch.setattr(
        loop, "add_signal_handler", lambda sig, callback, *args: registered.update({sig: callback})
    )
    calls: list[str] = []
    install_stop_handlers(loop, lambda: calls.append("stop"))
    assert set(registered) == {signal.SIGTERM, signal.SIGINT}
    callback = registered[signal.SIGTERM]
    assert callable(callback)
    callback()
    assert calls == ["stop"]


@pytest.mark.windows_only
async def test_windows_sigint_calls_stop() -> None:
    assert threading.current_thread() is threading.main_thread()
    loop = asyncio.get_running_loop()
    stopped = asyncio.Event()
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGBREAK)}
    try:
        install_stop_handlers(loop, stopped.set)
        signal.raise_signal(signal.SIGINT)
        await asyncio.wait_for(stopped.wait(), timeout=2.0)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
