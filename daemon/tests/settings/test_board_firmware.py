"""The board wizard with the installer's firmware (installer plan, I4, note 8): the versions, the
flash, its progress, and the daemon's wiring of the flasher."""

import asyncio
from pathlib import Path
from typing import Any, cast

import pytest

from tests.helpers.clock import FakeClock
from tests.helpers.setup_context import setup_context
from tests.helpers.wait import wait_until
from tests.settings import conftest as settings_fixtures
from tests.settings.conftest import OpenApi
from zerknij import app
from zerknij.api import server
from zerknij.core.checks import Check, check_to_json
from zerknij.core.i18n import Message, Texts
from zerknij.core.setup import (
    ActionStep,
    CheckStep,
    InfoStep,
    SetupContext,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.core.topics import TopicState, TopicStatus
from zerknij.i18n import core_catalog
from zerknij.paths import Bundle, BundleFirmware
from zerknij.platform.base import Platform
from zerknij.platform.serial import AccessRule, PortCandidate, SerialPortHandle
from zerknij.settings import core_setup
from zerknij.settings.api import SCHEMA_PATH
from zerknij.settings.core_setup import (
    BOARD_SETUP,
    board_setup,
    check_udev,
    core_setups,
    firmware_versions,
    start_flash,
    wait_board,
    wait_flash,
)
from zerknij.settings.wizard import SETUP_PATH
from zerknij.usblink.flash import FirmwareFlasher

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24

config_dir = settings_fixtures.config_dir
open_api = settings_fixtures.open_api

BUNDLED = "a9a2d2b"
OLD = "4d8c272"
NAME = "check_name.firmware"
BOARD_PORT = "/dev/ttyACM0"


class FakeSerial:
    """`SerialPorts` with fixed candidates; nothing is opened."""

    def __init__(self, *names: str) -> None:
        self.names = names

    def candidates(self) -> list[PortCandidate]:
        return [
            PortCandidate(Path(f"/dev/{name}"), f"1-{i}:1:{i}") for i, name in enumerate(self.names)
        ]

    async def open(self, path: Path) -> SerialPortHandle:
        raise AssertionError("no port is opened")

    def looks_like_port(self, path: str) -> bool:
        return False

    async def diagnose(self) -> list[Check]:
        return []

    def access_rule(self) -> AccessRule | None:
        return None


class FakeStore:
    def __init__(self, display_usb: dict[str, Any] | None) -> None:
        self.display_usb = display_usb

    def get(self, name: str) -> TopicState | None:
        assert name == "health"
        if self.display_usb is None:
            return None
        return TopicState(status=TopicStatus.OK, data={"display_usb": self.display_usb})


def connected(firmware: str | None) -> dict[str, Any]:
    return {"state": "connected", "port": BOARD_PORT, "firmware": firmware}


SEARCHING: dict[str, Any] = {"state": "searching"}


class Starts:
    """`FirmwareFlasher.start` replaced: records the ports, starts nothing."""

    def __init__(self, flasher: FirmwareFlasher) -> None:
        self.ports: list[str] = []
        self.flasher = flasher

    def __call__(self, port: str) -> bool:
        self.ports.append(port)
        self.flasher.state = "flashing"
        return True


async def never(*_argv: str, **_kwargs: Any) -> Any:
    raise AssertionError("esptool is not run here")


def make_flasher(clock: FakeClock) -> FirmwareFlasher:
    firmware = BundleFirmware(file=Path("/opt/zerknij/fw.bin"), version=BUNDLED)
    return FirmwareFlasher(
        firmware, python=Path("/opt/zerknij/python"), link=None, spawn=never, clock=clock
    )


def context(
    display_usb: dict[str, Any] | None,
    serial: Any = None,
    *,
    flasher: FirmwareFlasher | None = None,
    clock: FakeClock | None = None,
) -> SetupContext:
    clock = clock or FakeClock()
    return setup_context(
        "display_usb",
        platform=Platform(name="test", serial=serial if serial is not None else FakeSerial()),
        store=cast(Any, FakeStore(display_usb)),
        state=flasher if flasher is not None else make_flasher(clock),
        clock=clock,
    )


def versions_line(board: str | Message, ok: bool) -> Check:
    return Check(
        NAME, ok, "display_usb.check.firmware_versions", {"board": board, "bundle": BUNDLED}
    )


# --- the steps -----------------------------------------------------------------------------------


def test_no_firmware_steps_without_bundle() -> None:
    assert board_setup(False) == BOARD_SETUP
    assert BOARD_SETUP.steps == (CheckStep("udev", check_udev), WaitStep("board", wait_board))
    assert core_setups(firmware=False) == {"display_usb": BOARD_SETUP}
    assert core_setup.CORE_SETUPS == {"display_usb": BOARD_SETUP}


def test_firmware_steps_with_bundle() -> None:
    spec = board_setup(True)
    assert spec.steps == (
        CheckStep("udev", check_udev),
        InfoStep("firmware", values=firmware_versions),
        ActionStep("flash", start_flash, button="display_usb.setup.flash.button"),
        WaitStep("flashing", wait_flash, interval_s=1.0),
        WaitStep("board", wait_board),
    )
    assert core_setups(firmware=True) == {"display_usb": spec}


async def test_versions_line_equal_and_different() -> None:
    equal = await firmware_versions(context(connected(BUNDLED)))
    assert equal == StepOutcome(ok=True, lines=(versions_line(BUNDLED, True),))
    different = await firmware_versions(context(connected(OLD)))
    assert different == StepOutcome(ok=True, lines=(versions_line(OLD, False),))


async def test_versions_line_without_board() -> None:
    no_answer = Message("display_usb.check.firmware_no_answer")
    for display_usb in (None, SEARCHING, connected(None)):
        outcome = await firmware_versions(context(display_usb))
        assert outcome == StepOutcome(ok=True, lines=(versions_line(no_answer, False),))


async def test_start_flash_current_does_not_flash(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = context(connected(BUNDLED), FakeSerial("ttyACM0"))
    flasher = cast(FirmwareFlasher, ctx.state)
    starts = Starts(flasher)
    monkeypatch.setattr(flasher, "start", starts)
    outcome = await start_flash(ctx)
    assert outcome == StepOutcome(
        ok=True, lines=(Check(NAME, True, "display_usb.check.firmware_current"),)
    )
    assert starts.ports == []


async def test_start_flash_no_port(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = context(SEARCHING, FakeSerial())
    starts = Starts(cast(FirmwareFlasher, ctx.state))
    monkeypatch.setattr(ctx.state, "start", starts)
    outcome = await start_flash(ctx)
    assert outcome == StepOutcome(
        ok=False, lines=(Check(NAME, False, "display_usb.check.flash_no_port"),)
    )
    assert starts.ports == []


async def test_start_flash_several_ports(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = context(None, FakeSerial("ttyACM0", "ttyACM1"))
    starts = Starts(cast(FirmwareFlasher, ctx.state))
    monkeypatch.setattr(ctx.state, "start", starts)
    outcome = await start_flash(ctx)
    assert outcome == StepOutcome(
        ok=False, lines=(Check(NAME, False, "display_usb.check.flash_several_ports"),)
    )
    assert starts.ports == []


async def test_start_flash_starts_flasher_on_board_port(monkeypatch: pytest.MonkeyPatch) -> None:
    started = StepOutcome(ok=True, lines=(Check(NAME, True, "display_usb.check.flash_started"),))
    # A connected board: its port, even with other candidates around.
    ctx = context(connected(OLD), FakeSerial("ttyACM5", "ttyACM6"))
    starts = Starts(cast(FirmwareFlasher, ctx.state))
    monkeypatch.setattr(ctx.state, "start", starts)
    assert await start_flash(ctx) == started
    assert starts.ports == [BOARD_PORT]
    # Already flashing: started, nothing new.
    assert await start_flash(ctx) == started
    assert starts.ports == [BOARD_PORT]
    # No board connected: the single candidate.
    ctx = context(SEARCHING, FakeSerial("ttyACM3"))
    starts = Starts(cast(FirmwareFlasher, ctx.state))
    monkeypatch.setattr(ctx.state, "start", starts)
    assert await start_flash(ctx) == started
    assert starts.ports == ["/dev/ttyACM3"]


async def test_wait_flash_progress() -> None:
    ctx = context(SEARCHING)
    flasher = cast(FirmwareFlasher, ctx.state)
    flasher.state, flasher.progress = "flashing", 45
    line = Check(NAME, True, "display_usb.check.flash_progress", {"percent": 45})
    assert await wait_flash(ctx) == WaitOutcome(done=False, line=line)


async def test_wait_flash_failed_line() -> None:
    ctx = context(SEARCHING)
    flasher = cast(FirmwareFlasher, ctx.state)
    flasher.state, flasher.error = "failed", "A fatal error occurred: No serial data received."
    line = Check(
        NAME,
        False,
        "display_usb.check.flash_failed",
        {"error": "A fatal error occurred: No serial data received."},
    )
    assert await wait_flash(ctx) == WaitOutcome(done=False, line=line)


async def test_wait_flash_failed_without_error_line_shows_exit_code() -> None:
    ctx = context(SEARCHING)
    flasher = cast(FirmwareFlasher, ctx.state)
    flasher.state, flasher.error, flasher.exit_code = "failed", None, 3
    outcome = await wait_flash(ctx)
    exit_code = Message("display_usb.check.flash_exit_code", {"code": 3})
    line = Check(NAME, False, "display_usb.check.flash_failed", {"error": exit_code})
    assert outcome == WaitOutcome(done=False, line=line)
    rendered = {
        language: Texts(language, core_catalog(language)).render(Message(line.code, line.params))
        for language in ("pl", "en")
    }
    assert rendered == {
        "pl": "esptool: kod wyjścia 3. Przytrzymaj BOOT, podłącz płytkę ponownie i spróbuj"
        " jeszcze raz (Wstecz)",
        "en": "esptool: exit code 3. Hold BOOT, connect the board again and try once more (Back)",
    }


async def test_wait_flash_done_when_board_reports_version() -> None:
    clock = FakeClock()
    flasher = make_flasher(clock)
    flasher.state, flasher.progress, flasher.finished_at = "done", 100, clock.monotonic()
    # The board has not come back yet: not done, without a failure.
    waiting = await wait_flash(context(SEARCHING, flasher=flasher, clock=clock))
    assert waiting.done is False
    assert waiting.line is not None and waiting.line.ok
    old = await wait_flash(context(connected(OLD), flasher=flasher, clock=clock))
    assert old.done is False
    done = await wait_flash(context(connected(BUNDLED), flasher=flasher, clock=clock))
    line = Check(NAME, True, "display_usb.check.flash_done", {"version": BUNDLED})
    assert done == WaitOutcome(done=True, line=line)
    # Idle with the bundle's version already on the board (the flash step found it current).
    idle = await wait_flash(context(connected(BUNDLED), clock=clock))
    current = Check(NAME, True, "display_usb.check.firmware_current")
    assert idle == WaitOutcome(done=True, line=current)


async def test_wait_flash_times_out_after_30_s() -> None:
    clock = FakeClock()
    flasher = make_flasher(clock)
    flasher.state, flasher.progress, flasher.finished_at = "done", 100, clock.monotonic()
    clock.advance(29.9)
    early = await wait_flash(context(connected(OLD), flasher=flasher, clock=clock))
    assert early.done is False
    assert early.line is not None and early.line.ok
    clock.advance(0.1)
    late = await wait_flash(context(connected(OLD), flasher=flasher, clock=clock))
    line = Check(NAME, False, "display_usb.check.flash_no_new_version")
    assert late == WaitOutcome(done=False, line=line)
    # The board shows up with the new version after all.
    clock.advance(60)
    done = await wait_flash(context(connected(BUNDLED), flasher=flasher, clock=clock))
    assert done.done is True


# --- the daemon --------------------------------------------------------------------------------


async def test_core_owner_gets_flasher_state(
    open_api: OpenApi, monkeypatch: pytest.MonkeyPatch, config_dir: Path, tmp_path: Path
) -> None:
    image = tmp_path / "bundle" / "share" / "firmware" / f"zerknij-{BUNDLED}.bin"
    bundle = Bundle(
        root=tmp_path / "bundle",
        version=f"0.1.0+{BUNDLED}",
        commit=BUNDLED,
        firmware=BundleFirmware(file=image, version=BUNDLED),
    )
    monkeypatch.setattr(app.paths, "bundle", lambda: bundle)
    (config_dir / "config.yaml").write_text("version: 2\n", encoding="utf-8")
    api = await open_api(modules=[])
    daemon = api.daemon
    assert isinstance(daemon.flasher, FirmwareFlasher)
    assert daemon._setup_state("display_usb") is daemon.flasher
    body = await api.json(SCHEMA_PATH)
    assert body["core"]["setup"] == {"display_usb": board_setup(True).to_json()}
    # The handlers get the flasher (else their step would fail): no board on the test platform.
    path = SETUP_PATH.format(owner="display_usb", step="flash")
    reply = await api.post(path, {"op": "run", "draft": {}})
    assert reply.status == 200, reply.text
    line = check_to_json(Check(NAME, False, "display_usb.check.flash_no_port"))
    assert reply.json()["lines"] == [line]


async def test_no_flasher_without_bundle(open_api: OpenApi, config_dir: Path) -> None:
    (config_dir / "config.yaml").write_text("version: 2\n", encoding="utf-8")
    api = await open_api(modules=[])
    assert api.daemon.flasher is None
    assert api.daemon._setup_state("display_usb") is None
    body = await api.json(SCHEMA_PATH)
    assert body["core"]["setup"] == {"display_usb": BOARD_SETUP.to_json()}


async def test_daemon_stop_ends_a_running_flash(
    monkeypatch: pytest.MonkeyPatch, config_dir: Path, tmp_path: Path
) -> None:
    from tests.test_app import NO_BUS, make_daemon
    from tests.usblink.test_flash import FakeEsptool

    firmware = BundleFirmware(file=tmp_path / "fw.bin", version=BUNDLED)
    bundle = Bundle(root=tmp_path, version="0.1.0", commit=BUNDLED, firmware=firmware)
    monkeypatch.setattr(app.paths, "bundle", lambda: bundle)
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", state_dir=tmp_path / "state", modules=[])
    await daemon.start()
    flasher = daemon.flasher
    assert flasher is not None
    spawn = FakeEsptool("write_flash.txt", hang=True, link=daemon.usb_link)
    monkeypatch.setattr(flasher, "_spawn", spawn)
    assert flasher.start("/dev/ttyACM0")
    await wait_until(lambda: flasher.progress > 0, timeout=10)
    assert daemon.usb_link is not None and daemon.usb_link.released
    loop = asyncio.get_running_loop()
    started = loop.time()
    await daemon.stop()
    assert loop.time() - started < server.STOP_MAX_S
    (process,) = spawn.processes
    assert process.returncode is not None
    assert not daemon.usb_link.released
