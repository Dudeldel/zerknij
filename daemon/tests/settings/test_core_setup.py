"""The board wizard of the core key `display_usb` (plan S21, note 21): the udev rule, the board."""

from datetime import datetime
from pathlib import Path
from typing import Any, cast

import pytest

from tests.helpers.setup_context import setup_context
from tests.helpers.wait import wait_until
from tests.platform.linux.test_serial_modemmanager import RULE, rule_dirs
from tests.settings import conftest as settings_fixtures
from tests.settings.conftest import OpenApi
from tests.test_app import NO_BUS, private_bus_platform
from zerknij.core.checks import Check, check_to_json
from zerknij.core.clock import TZ
from zerknij.core.i18n import Message
from zerknij.core.setup import (
    CheckStep,
    CopyValue,
    SetupContext,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.core.topics import TopicState, TopicStatus
from zerknij.platform.base import Platform
from zerknij.platform.linux.serial import LinuxSerialPorts
from zerknij.platform.serial import AccessRule, PortCandidate, SerialPortHandle
from zerknij.settings.api import SCHEMA_PATH
from zerknij.settings.core_setup import BOARD_SETUP, CORE_SETUPS, check_udev, wait_board

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


config_dir = settings_fixtures.config_dir
open_api = settings_fixtures.open_api

COMMAND = "echo rule | sudo tee /etc/udev/rules.d/70-zerknij-esp.rules"
PORT = "/dev/ttyACM0"
SINCE = datetime(2026, 10, 23, 9, 30, tzinfo=TZ)


class FakeSerial:
    """`SerialPorts` with a fixed access rule; finds no board."""

    def __init__(self, rule: AccessRule | None) -> None:
        self.rule = rule
        self.calls = 0

    def candidates(self) -> list[PortCandidate]:
        return []

    async def open(self, path: Path) -> SerialPortHandle:
        raise AssertionError("no port is opened")

    def looks_like_port(self, path: str) -> bool:
        return path == PORT

    async def diagnose(self) -> list[Check]:
        return []

    def access_rule(self) -> AccessRule | None:
        self.calls += 1
        return self.rule


def platform(serial: Any) -> Platform:
    return Platform(name="test", serial=serial)


def test_the_core_wizards() -> None:
    assert CORE_SETUPS == {"display_usb": BOARD_SETUP}
    assert BOARD_SETUP.steps == (CheckStep("udev", check_udev), WaitStep("board", wait_board))


# --- udev ----------------------------------------------------------------------------------------


class FakeStore:
    def __init__(self, state: TopicState | None) -> None:
        self.state = state

    def get(self, name: str) -> TopicState | None:
        assert name == "health"
        return self.state


def health(display_usb: dict[str, Any], status: TopicStatus = TopicStatus.OK) -> TopicState:
    data = {"display_usb": display_usb}  # the rest of `health` is not read
    return TopicState(status=status, data=data)


def udev_context(serial: Any, state: TopicState | None = None) -> SetupContext:
    """A context of the board wizard: `serial` on the platform, `state` as the `health` topic."""
    return setup_context(
        "display_usb", platform=platform(serial), store=cast(Any, FakeStore(state))
    )


async def test_a_present_rule_passes() -> None:
    serial = FakeSerial(AccessRule(present=True, command=COMMAND))
    outcome = await check_udev(udev_context(serial))
    assert outcome == StepOutcome(
        ok=True, lines=(Check("check_name.usb_udev", True, "display_usb.check.rule_present"),)
    )
    assert serial.calls == 1


async def test_a_missing_rule_gives_the_command_to_copy() -> None:
    serial = FakeSerial(AccessRule(present=False, command=COMMAND))
    outcome = await check_udev(udev_context(serial))
    assert outcome == StepOutcome(
        ok=False,
        lines=(
            Check(
                "check_name.usb_udev",
                False,
                "display_usb.check.rule_missing",
                hint_code="display_usb.check.rule_hint",
            ),
        ),
        values=(CopyValue(Message("display_usb.setup.udev.command"), COMMAND),),
    )


CONNECTED = {"state": "connected", "port": PORT, "firmware": "4d8c272"}


async def test_a_working_board_passes_whatever_the_rule() -> None:
    """A board already connected with nothing in the way needs no rule (e.g. the `dialout` group,
    or a rule the check does not recognise)."""
    serial = FakeSerial(AccessRule(present=False, command=COMMAND))
    outcome = await check_udev(udev_context(serial, health(CONNECTED)))
    assert outcome == StepOutcome(
        ok=True, lines=(Check("check_name.usb_udev", True, "display_usb.check.board_connected"),)
    )
    assert serial.calls == 0


@pytest.mark.parametrize(
    "entry",
    [
        {"state": "searching"},
        {"state": "connected", "port": PORT, "problem": "version"},
        {"state": "searching", "port": PORT, "problem": "permission"},
        {"state": "disabled"},
    ],
)
async def test_a_missing_rule_fails_while_the_board_does_not_work(entry: dict[str, Any]) -> None:
    serial = FakeSerial(AccessRule(present=False, command=COMMAND))
    outcome = await check_udev(udev_context(serial, health(entry)))
    assert outcome.ok is False
    assert outcome.values == (CopyValue(Message("display_usb.setup.udev.command"), COMMAND),)
    stale = await check_udev(udev_context(serial, health(CONNECTED, status=TopicStatus.STALE)))
    assert stale.ok is False


async def test_no_rule_needed_on_this_platform() -> None:
    outcome = await check_udev(udev_context(FakeSerial(None)))
    assert outcome == StepOutcome(
        ok=True, lines=(Check("check_name.usb_udev", True, "display_usb.check.no_rule_needed"),)
    )


async def test_no_serial_ports_on_the_platform() -> None:
    outcome = await check_udev(udev_context(None))
    assert outcome.ok is False
    assert outcome.lines == (
        Check("check_name.usb_udev", False, "check.no_capability", {"capability": "SerialPorts"}),
    )


async def test_with_the_linux_rule_files(tmp_path: Path) -> None:
    """Fixture rule directories, never the real `/etc/udev/rules.d`."""
    dirs = rule_dirs(tmp_path)
    ports = LinuxSerialPorts(rule_dirs=tuple(dirs))
    ctx = udev_context(ports)
    missing = await check_udev(ctx)
    assert missing.ok is False
    (value,) = missing.values
    assert "70-zerknij-esp.rules" in value.value
    (dirs[0] / "70-zerknij-esp.rules").write_text(RULE + "\n", encoding="utf-8")
    assert (await check_udev(ctx)).ok is True


# --- board ---------------------------------------------------------------------------------------


async def poll(state: TopicState | None) -> WaitOutcome:
    ctx = setup_context(
        "display_usb", store=cast(Any, FakeStore(state)), platform=platform(FakeSerial(None))
    )
    return await wait_board(ctx)


async def test_done_once_the_board_is_connected() -> None:
    entry = {"state": "connected", "port": PORT, "firmware": "4d8c272", "since": SINCE.isoformat()}
    assert await poll(health(entry)) == WaitOutcome(
        done=True,
        line=Check(
            "check_name.display_usb",
            True,
            "check.usb_connected_since",
            {"port": PORT, "firmware": "4d8c272", "since": "09:30"},
        ),
    )


async def test_a_connected_board_without_access_is_not_done() -> None:
    entry = {"state": "searching", "port": PORT, "problem": "permission"}
    assert await poll(health(entry)) == WaitOutcome(
        done=False,
        line=Check("check_name.display_usb", False, "check.usb_permission", {"port": PORT}),
    )
    version = {"state": "connected", "port": PORT, "problem": "version"}
    outcome = await poll(health(version))
    assert outcome.done is False
    assert outcome.line == Check("check_name.display_usb", False, "check.usb_version")


async def test_searching_keeps_waiting_with_doctors_line() -> None:
    assert await poll(health({"state": "searching"})) == WaitOutcome(
        done=False, line=Check("check_name.display_usb", True, "check.usb_searching")
    )


async def test_a_disabled_link_points_at_the_core_card() -> None:
    assert await poll(health({"state": "disabled"})) == WaitOutcome(
        done=False,
        line=Check(
            "check_name.display_usb",
            False,
            "check.usb_disabled",
            hint_code="display_usb.setup.board.enable",
        ),
    )


@pytest.mark.parametrize(
    "state",
    [
        None,
        TopicState(status=TopicStatus.ERROR),
        health({"state": "connected"}, status=TopicStatus.STALE),
        TopicState(status=TopicStatus.OK, data={"display_usb": {"state": "nonsense"}}),
    ],
)
async def test_no_current_health_keeps_waiting(state: TopicState | None) -> None:
    assert await poll(state) == WaitOutcome(done=False)


# --- through the daemon --------------------------------------------------------------------------


async def test_the_engine_serves_the_board_wizard(open_api: OpenApi) -> None:
    serial = FakeSerial(AccessRule(present=False, command=COMMAND))
    api = await open_api(platform=private_bus_platform(NO_BUS, serial=serial))
    schema = await api.json(SCHEMA_PATH)
    assert schema["core"]["setup"] == {"display_usb": BOARD_SETUP.to_json()}

    reply = await api.post("/api/v1/settings/setup/display_usb/udev", {"op": "run", "draft": {}})
    assert reply.status == 200, reply.text
    body = reply.json()
    assert body["ok"] is False
    assert body["values"] == [
        {
            "label": Message("display_usb.setup.udev.command").to_json(),
            "value": COMMAND,
            "secret": False,
        }
    ]

    def health_ok() -> bool:
        state = api.daemon.store.get("health")
        return state is not None and state.status == TopicStatus.OK

    await wait_until(health_ok)
    reply = await api.post("/api/v1/settings/setup/display_usb/board", {"op": "poll", "draft": {}})
    assert reply.status == 200, reply.text
    searching = Check("check_name.display_usb", True, "check.usb_searching")
    assert reply.json() == {"done": False, "line": check_to_json(searching)}


def test_doctor_and_the_wizard_share_the_board_line() -> None:
    from zerknij import doctor
    from zerknij.settings import core_setup
    from zerknij.usblink.status import display_usb_line

    assert doctor.display_usb_line is display_usb_line
    assert core_setup.display_usb_line is display_usb_line
