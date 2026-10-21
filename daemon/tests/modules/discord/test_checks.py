"""`doctor` line of the discord module: bus monitor and whether Discord is running."""

import pytest

from tests.helpers.fake_dbus import FakeDiscordApp, start_private_bus
from zerknij.core.checks import Check
from zerknij.modules.discord.checks import check_discord
from zerknij.platform.linux.notifications import LinuxNotificationMonitor

pytestmark = pytest.mark.linux_only

NO_SESSION_BUS = "unix:path=/nonexistent/ds-doctor-desktop-session"


async def test_discord_not_running(private_bus: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    assert await check_discord(LinuxNotificationMonitor()) == Check(
        "Discord", True, "Discord nie działa"
    )


async def test_discord_running(private_bus: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    async with FakeDiscordApp() as app:
        await app.start(private_bus)
        assert await check_discord(LinuxNotificationMonitor()) == Check(
            "Discord", True, "Discord uruchomiony"
        )


async def test_discord_monitor_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    async with start_private_bus(deny_monitor=True) as bus:
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", bus.address)
        assert await check_discord(LinuxNotificationMonitor()) == Check(
            "Discord",
            False,
            "odmowa monitora szyny DBus (org.freedesktop.DBus.Error.AccessDenied)",
        )


async def test_discord_without_session_bus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    assert await check_discord(LinuxNotificationMonitor()) == Check(
        "Discord", False, "brak szyny sesji DBus"
    )


async def test_discord_without_notification_monitor() -> None:
    assert await check_discord(None) == Check(
        "Discord", False, "Brak NotificationMonitor na tej platformie"
    )
