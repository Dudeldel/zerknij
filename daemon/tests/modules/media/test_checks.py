"""`doctor` line of the media module."""

import pytest

from tests.helpers.config import make_config
from tests.helpers.fake_mpris import ExportPlayer
from tests.helpers.platform import fake_platform
from zerknij.core.checks import Check
from zerknij.doctor import module_checks
from zerknij.modules.media import MODULE
from zerknij.modules.media.checks import check_media
from zerknij.modules.media.config import MediaConfig
from zerknij.platform.linux.media import LinuxMediaControl

pytestmark = pytest.mark.linux_only

PLAYER = MediaConfig(player="testplayer")
NO_SESSION_BUS = "unix:path=/nonexistent/ds-doctor-desktop-session"


async def test_media_with_player_running(
    private_bus: str, players: ExportPlayer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    await players()
    assert await check_media(PLAYER, LinuxMediaControl()) == Check(
        "media (testplayer)", True, "odtwarzacz działa"
    )


async def test_media_without_player(private_bus: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    assert await check_media(PLAYER, LinuxMediaControl()) == Check(
        "media (testplayer)", True, "odtwarzacz nie działa (temat media: available false)"
    )


async def test_media_without_session_bus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    assert await check_media(MediaConfig(), LinuxMediaControl()) == Check(
        "media (spotify)", False, "DBus: brak szyny sesji"
    )


async def test_media_without_media_control() -> None:
    assert await check_media(MediaConfig(), None) == Check(
        "media (spotify)", False, "Brak MediaControl na tej platformie"
    )


async def test_module_gives_one_line_with_the_configured_player(
    private_bus: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    checks, _ = await module_checks(
        make_config(media=PLAYER), None, fake_platform(media=LinuxMediaControl()), [MODULE]
    )
    assert checks == [
        Check("media (testplayer)", True, "odtwarzacz nie działa (temat media: available false)")
    ]


async def test_module_without_the_capability_gives_the_platform_reason() -> None:
    checks, _ = await module_checks(make_config(), None, fake_platform(), [MODULE])
    assert checks == [
        Check("moduł media", False, "Wymaga MediaControl, niedostępne na tej platformie")
    ]


async def test_module_switched_off_gives_the_config_reason() -> None:
    checks, _ = await module_checks(
        make_config(media={"enabled": False}),
        None,
        fake_platform(media=LinuxMediaControl()),
        [MODULE],
    )
    assert checks == [Check("moduł media", True, "Wyłączony w config.yaml (enabled: false)")]
