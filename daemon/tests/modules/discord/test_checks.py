"""`doctor` line of the discord module: bus monitor and whether Discord is running."""

import pytest

from tests.helpers.doctor_lines import line
from tests.helpers.fake_dbus import FakeDiscordApp, start_private_bus
from zerknij.modules.discord.checks import check_discord
from zerknij.platform.linux.notifications import LinuxNotificationMonitor

pytestmark = pytest.mark.linux_only

NO_SESSION_BUS = "unix:path=/nonexistent/ds-doctor-desktop-session"


async def test_discord_not_running(private_bus: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    assert line(await check_discord(LinuxNotificationMonitor())) == "✔ Discord: Discord nie działa"


async def test_discord_running(private_bus: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    async with FakeDiscordApp() as app:
        await app.start(private_bus)
        assert (
            line(await check_discord(LinuxNotificationMonitor()))
            == "✔ Discord: Discord uruchomiony"
        )


async def test_discord_monitor_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    async with start_private_bus(deny_monitor=True) as bus:
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", bus.address)
        assert (
            line(await check_discord(LinuxNotificationMonitor()))
            == "✘ Discord: odmowa monitora szyny DBus (org.freedesktop.DBus.Error.AccessDenied)"
        )


async def test_discord_without_session_bus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    assert (
        line(await check_discord(LinuxNotificationMonitor())) == "✘ Discord: brak szyny sesji DBus"
    )


async def test_discord_without_notification_monitor() -> None:
    assert (
        line(await check_discord(None)) == "✘ Discord: Brak NotificationMonitor na tej platformie"
    )
