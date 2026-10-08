"""Daemon z łączem USB: start po API, `health.display_usb`, zatrzymanie, `display_usb.enabled`."""

import asyncio
from pathlib import Path

import aiohttp
import pytest

from deskstation.app import SHUTDOWN_TIMEOUT_S
from deskstation.config import DisplayUsbConfig
from deskstation.usblink import link as usb_link_module
from deskstation.usblink import scan
from deskstation.usblink.frames import FrameType
from deskstation.usblink.scan import PortCandidate
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.serial import FakeSysfs, make_pty_pair
from tests.helpers.usb_board import FakeBoard
from tests.test_app import AUTH, make_daemon
from tests.test_app_extensions import base_url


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
            raise AssertionError(f"health.display_usb nie osiągnął {state}: {usb}")
        await asyncio.sleep(0.05)


async def test_board_connects_and_daemon_stop_ends_session(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeSysfs(tmp_path / "usb")
    monkeypatch.setattr(scan, "SYSFS_ROOT", fake.sysfs_root)
    monkeypatch.setattr(scan, "DEV_ROOT", fake.dev_root)
    pair = make_pty_pair()
    fake.add_device("ttyACM0", target=pair.path)
    desktop = await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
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
                or name in ("clock", "weather", "health", "session")
                for name, state in last["topics"].items()
            )
    finally:
        if not stopped:
            await daemon.stop()
        pair.close()
        desktop.bus.disconnect()


async def test_disabled_link_never_touches_sysfs(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []

    def recording(*args: object) -> list[PortCandidate]:
        calls.append(args)
        return []

    monkeypatch.setattr(usb_link_module, "find_candidates", recording)
    monkeypatch.setattr(scan, "find_candidates", recording)
    desktop = await export_desktop(private_bus)
    daemon = make_daemon(
        private_bus, tmp_path / "state.db", display_usb=DisplayUsbConfig(enabled=False)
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
        assert calls == []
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
