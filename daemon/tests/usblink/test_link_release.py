"""`UsbDisplayLink.port_released`: the board's port handed over (to esptool) and taken back."""

import asyncio

import pytest

from tests.helpers.usb_board import FakeBoard
from tests.helpers.wait import wait_until
from tests.usblink.conftest import FAST, UsbRig
from tests.usblink.test_link import connect, count_opens, types
from zerknij.api import server

pytestmark = pytest.mark.linux_only


async def test_release_closes_open_port_and_ends_sessions(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with link.port_released():
            assert loop.time() - started < server.STOP_MAX_S
            assert not link._tasks  # no port task left on return
            assert not link._boards
            assert link.owner is None
            await board.wait_for(lambda: board.ends() == [4001])
            snapshot = board.texts()[-1]
            assert snapshot["type"] == "snapshot"
            assert snapshot["topics"]["mail"]["status"] == "redacted"


async def test_no_probe_while_released(rig: UsbRig, monkeypatch: pytest.MonkeyPatch) -> None:
    opened = count_opens(monkeypatch)
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)
        assert len(opened) == 1
        async with link.port_released():
            rig.plug("ttyACM1", devnum=3, usb_path="1-3")  # a new board while released
            rig.sysfs.set_devnum("1-2", 9)  # and the first one plugged in again
            await asyncio.sleep(FAST.scan_interval_s * 10)
            assert len(opened) == 1
            assert not link._tasks
            await board.hello(attempt=8)  # nobody reads the port now
            await asyncio.sleep(0.05)
            assert link.health().state == "searching"


async def test_scanning_resumes_after_release(rig: UsbRig, monkeypatch: pytest.MonkeyPatch) -> None:
    opened = count_opens(monkeypatch)
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)
        async with link.port_released():
            pass
        await wait_until(lambda: len(opened) == 2)
        board.frames.clear()
        await board.hello(attempt=9)
        await board.wait_for(lambda: types(board)[:2] == ["hello", "snapshot"])
        assert link.health().state == "connected"


async def test_health_searching_while_released(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)
        assert link.health().state == "connected"
        async with link.port_released():
            health = link.health()
            assert (health.state, health.port, health.firmware) == ("searching", None, None)


async def test_release_twice_raises(rig: UsbRig, monkeypatch: pytest.MonkeyPatch) -> None:
    opened = count_opens(monkeypatch)
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)
        async with link.port_released():
            with pytest.raises(RuntimeError):
                async with link.port_released():
                    pass
            # The failed second release leaves the first one in force.
            await asyncio.sleep(FAST.scan_interval_s * 5)
            assert len(opened) == 1
            assert link.health().state == "searching"
        await wait_until(lambda: len(opened) == 2)


async def test_release_while_closing(rig: UsbRig, monkeypatch: pytest.MonkeyPatch) -> None:
    opened = count_opens(monkeypatch)
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)

        async def release() -> None:
            async with link.port_released():
                await asyncio.sleep(0.05)

        loop = asyncio.get_running_loop()
        started = loop.time()
        await asyncio.gather(link.close(), release())
        assert loop.time() - started < server.STOP_MAX_S
        await board.wait_for(lambda: board.ends() == [4001])
        assert not link._boards
        assert not link._tasks
        # Released after the stop: the link stays closed.
        async with link.port_released():
            pass
        await asyncio.sleep(FAST.scan_interval_s * 5)
        assert len(opened) == 1
