"""Daemon with USB link: start after the API, `health.display_usb`, stop, `display_usb.enabled`."""

import asyncio
from pathlib import Path

import aiohttp
import pytest

from tests.helpers.fake_dbus import export_desktop
from tests.helpers.serial import FakeSysfs, make_pty_pair
from tests.helpers.usb_board import FakeBoard
from tests.test_app import AUTH, make_daemon, private_bus_platform
from tests.test_app_extensions import base_url
from zerknij.app import SHUTDOWN_TIMEOUT_S
from zerknij.config import DisplayUsbConfig
from zerknij.core.checks import Check
from zerknij.platform.linux.serial import LinuxSerialPorts
from zerknij.platform.serial import AccessRule, PortCandidate, SerialPortHandle
from zerknij.usblink.frames import FrameType

pytestmark = pytest.mark.linux_only


async def health_display_usb(daemon: object) -> dict[str, object]:
    base = base_url(daemon)  # type: ignore[arg-type]
    async with (
        aiohttp.ClientSession(headers=AUTH) as http,
        http.get(f"{base}/api/v1/state") as response,
    ):
        body = await response.json()
    usb: dict[str, object] = body["topics"]["health"]["data"]["display_usb"]
    return usb


async def wait_health(daemon: object, state: str, timeout: float = 5.0) -> dict[str, object]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        try:
            usb = await health_display_usb(daemon)
        except (KeyError, TypeError):
            usb = {}
        if usb.get("state") == state:
            return usb
        if loop.time() > deadline:
            raise AssertionError(f"health.display_usb did not reach {state}: {usb}")
        await asyncio.sleep(0.05)


async def test_board_connects_and_daemon_stop_ends_session(
    private_bus: str, tmp_path: Path
) -> None:
    fake = FakeSysfs(tmp_path / "usb")
    pair = make_pty_pair()
    fake.add_device("ttyACM0", target=pair.path)
    desktop = await export_desktop(private_bus)
    serial = LinuxSerialPorts(sysfs_root=fake.sysfs_root, dev_root=fake.dev_root)
    platform = private_bus_platform(private_bus, serial=serial)
    daemon = make_daemon(private_bus, tmp_path / "state.db", platform=platform)
    assert daemon.usb_link is not None
    await daemon.start()
    stopped = False
    try:
        async with FakeBoard(pair) as board:
            await board.hello(attempt=3, firmware="0.2.0")
            await board.wait_for(lambda: len(board.texts()) >= 2)
            assert [m["type"] for m in board.texts()[:2]] == ["hello", "snapshot"]
            usb = await wait_health(daemon, "connected")
            assert usb["port"] == str(fake.dev_root / "ttyACM0")
            assert usb["firmware"] == "0.2.0"
            assert isinstance(usb["since"], str)

            loop = asyncio.get_running_loop()
            started = loop.time()
            await daemon.stop()
            stopped = True
            assert loop.time() - started < SHUTDOWN_TIMEOUT_S
            await board.wait_for(lambda: board.ends() == [4001])
            last = board.texts()[-1]
            assert last["type"] == "snapshot"
            texts = board.of_type(FrameType.TEXT)
            assert board.frames.index(texts[-1]) == len(board.frames) - 2
            assert all(
                state["status"] in ("redacted", "disabled", "unavailable")
                or name in ("clock", "weather", "health", "session", "layout")
                for name, state in last["topics"].items()
            )
    finally:
        if not stopped:
            await daemon.stop()
        pair.close()
        desktop.bus.disconnect()


class RecordingSerial:
    """`SerialPorts` that records every use."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def candidates(self) -> list[PortCandidate]:
        self.calls.append("candidates")
        return []

    async def open(self, path: Path) -> SerialPortHandle:
        self.calls.append("open")
        raise AssertionError("no port is opened")

    def looks_like_port(self, path: str) -> bool:
        self.calls.append("looks_like_port")
        return False

    async def diagnose(self) -> list[Check]:
        self.calls.append("diagnose")
        return []

    def access_rule(self) -> AccessRule | None:
        self.calls.append("access_rule")
        return None


async def test_disabled_link_never_touches_sysfs(private_bus: str, tmp_path: Path) -> None:
    serial = RecordingSerial()
    desktop = await export_desktop(private_bus)
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        display_usb=DisplayUsbConfig(enabled=False),
        platform=private_bus_platform(private_bus, serial=serial),
    )
    assert daemon.usb_link is None
    await daemon.start()
    try:
        usb = await wait_health(daemon, "disabled")
        assert usb == {
            "state": "disabled",
            "port": None,
            "firmware": None,
            "since": None,
            "problem": None,
        }
        await asyncio.sleep(0.1)
        assert serial.calls == []
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


async def test_enabled_link_reports_searching_without_board(
    private_bus: str, tmp_path: Path
) -> None:
    desktop = await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    try:
        usb = await wait_health(daemon, "searching")
        assert usb["port"] is None and usb["problem"] is None
    finally:
        await daemon.stop()
        desktop.bus.disconnect()
