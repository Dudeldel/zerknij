"""The Discord wizard (plan S20): whether Discord runs (the `doctor` line), then the save."""

from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from tests.helpers.clock import FakeClock
from tests.helpers.doctor_lines import line
from tests.helpers.fake_dbus import FakeDiscordApp, start_private_bus
from tests.settings import conftest as settings_fixtures
from tests.settings.conftest import OpenApi
from zerknij.core.checks import check_to_json
from zerknij.core.setup import CheckStep, SaveStep, SetupContext, StepOutcome
from zerknij.modules.discord import MODULE
from zerknij.modules.discord.checks import check_discord
from zerknij.modules.discord.setup import DISCORD_SETUP, check_running
from zerknij.platform.base import Platform
from zerknij.platform.linux.notifications import LinuxNotificationMonitor
from zerknij.settings.api import SCHEMA_PATH

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


# The settings API fixtures: a daemon with a logged-in panel session.
config_dir = settings_fixtures.config_dir
open_api = settings_fixtures.open_api


def context(platform: Platform) -> SetupContext:
    unused = cast(Any, None)
    return SetupContext(
        owner="discord",
        draft={},
        draft_secrets={},
        inputs={},
        secrets=None,
        config=None,
        state=None,
        http=unused,
        platform=platform,
        services={},
        store=unused,
        clock=FakeClock(),
        client_url="http://127.0.0.1:8765",
        language="pl",
    )


def monitored() -> Platform:
    return Platform(name="linux", notifications=LinuxNotificationMonitor())


def lines(outcome: StepOutcome) -> list[str]:
    return [line(check) for check in outcome.lines]


def test_wizard_steps() -> None:
    assert MODULE.setup is DISCORD_SETUP
    assert DISCORD_SETUP.steps == (CheckStep("running", check_running), SaveStep("save"))


async def test_running(private_bus: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    async with FakeDiscordApp() as app:
        await app.start(private_bus)
        outcome = await check_running(context(monitored()))
    assert outcome.ok is True
    assert lines(outcome) == ["✔ Discord: Discord uruchomiony"]


async def test_not_running_passes_as_in_doctor(
    private_bus: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The module works without Discord running: it shows data once Discord starts."""
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    outcome = await check_running(context(monitored()))
    assert outcome.ok is True
    assert lines(outcome) == ["✔ Discord: Discord nie działa"]


async def test_a_refused_monitor_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async with start_private_bus(deny_monitor=True) as bus:
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", bus.address)
        outcome = await check_running(context(monitored()))
    assert outcome.ok is False
    assert lines(outcome) == [
        "✘ Discord: odmowa monitora szyny DBus (org.freedesktop.DBus.Error.AccessDenied)"
    ]


async def test_without_the_capability() -> None:
    outcome = await check_running(context(Platform(name="other")))
    assert outcome.ok is False
    assert lines(outcome) == ["✘ Discord: Brak NotificationMonitor na tej platformie"]


async def test_through_the_daemon(open_api: OpenApi, config_dir: Path) -> None:
    """With no section the module does not run; the check (on the daemon's platform, here with
    no session bus) and the save work all the same."""
    config = config_dir / "config.yaml"
    config.write_text("version: 2\n", encoding="utf-8")
    api = await open_api()
    schema = await api.json(SCHEMA_PATH)
    (section,) = [s for s in schema["sections"] if s["id"] == "discord"]
    assert section["setup"] == DISCORD_SETUP.to_json()

    reply = await api.post("/api/v1/settings/setup/discord/running", {"op": "run"})
    assert reply.status == 200, reply.text
    expected = await check_discord(api.daemon.platform.notifications)
    assert line(expected) == "✘ Discord: brak szyny sesji DBus"
    assert reply.json() == {
        "ok": False,
        "lines": [check_to_json(expected)],
        "draft": {},
        "values": [],
    }

    reply = await api.post(
        "/api/v1/settings/setup/discord/save", {"op": "save", "draft": {}, "base": None}
    )
    assert reply.status == 200, reply.text
    assert yaml.safe_load(config.read_text(encoding="utf-8")) == {"version": 2, "discord": {}}
