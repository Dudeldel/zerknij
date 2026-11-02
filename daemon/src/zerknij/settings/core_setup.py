"""Wizards of the core keys (plan, note 21): a core key has no module, so no `Module.setup`.

`CORE_SETUPS` maps a core key of `config.yaml` (e.g. `display_usb`) to its wizard; the wizard
engine serves them next to the modules' wizards, and their texts are in the core catalogs
(`<key>.setup.<step>.title`).

The board wizard (`display_usb`, plan S21): `udev` checks the platform's rule for the board's port
(`SerialPorts.access_rule`; a board already connected passes without it) and, while it is
missing, gives the command that adds it to copy into a terminal (the panel never runs `sudo`);
`board` waits until `health.display_usb` says the board
is connected, with `doctor`'s "ekran USB" line. The link is on unless `display_usb.enabled` is
false, which only the Rdzeń card changes, so the wait points there.

With the installer's firmware (`board_setup(True)`, installer plan I4, note 8) three steps come
between them: `firmware` shows the board's version next to the bundle's, `flash` starts the
`FirmwareFlasher` (the handlers' `ctx.state`) on the board's port and `flashing` follows it until
the board reports the bundle's version.
"""

import asyncio
import math

from pydantic import ValidationError

from zerknij.core.checks import Check
from zerknij.core.i18n import Message, Param
from zerknij.core.setup import (
    ActionStep,
    CheckStep,
    CopyValue,
    InfoStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.core.topics import TopicStatus
from zerknij.platform.base import Capability
from zerknij.sources.health import DisplayUsbHealth
from zerknij.usblink.flash import FirmwareFlasher
from zerknij.usblink.status import display_usb_line

__all__ = [
    "BOARD_SETUP",
    "CORE_SETUPS",
    "board_setup",
    "check_udev",
    "core_setups",
    "firmware_versions",
    "start_flash",
    "wait_board",
    "wait_flash",
]

UDEV_NAME = "check_name.usb_udev"
FIRMWARE_NAME = "check_name.firmware"
# After a flash, how long the board has to come back with the bundle's version.
BOARD_REPORT_S = 30.0


def _board(ctx: SetupContext) -> DisplayUsbHealth | None:
    """`health.display_usb` as the daemon has it now, or None while `health` is not current."""
    state = ctx.store.get("health")
    if state is None or state.status != TopicStatus.OK or state.data is None:
        return None
    try:
        return DisplayUsbHealth.model_validate(state.data["display_usb"])
    except (LookupError, TypeError, ValidationError):
        return None


def _works(entry: DisplayUsbHealth | None) -> bool:
    return entry is not None and entry.state == "connected" and entry.problem is None


async def check_udev(ctx: SetupContext) -> StepOutcome:
    """✔ with the rule in place (or none needed on this platform), or with the board already
    connected (whatever gives it the port: a rule this check does not know, the `dialout` group);
    otherwise ✘ with the command to copy."""
    if _works(_board(ctx)):
        line = Check(UDEV_NAME, True, "display_usb.check.board_connected")
        return StepOutcome(ok=True, lines=(line,))
    serial = ctx.platform.serial
    if serial is None:
        params: dict[str, Param] = {"capability": str(Capability.SerialPorts)}
        return StepOutcome(
            ok=False, lines=(Check(UDEV_NAME, False, "check.no_capability", params),)
        )
    rule = await asyncio.to_thread(serial.access_rule)  # reads the rule files
    if rule is None:
        return StepOutcome(
            ok=True, lines=(Check(UDEV_NAME, True, "display_usb.check.no_rule_needed"),)
        )
    if rule.present:
        return StepOutcome(
            ok=True, lines=(Check(UDEV_NAME, True, "display_usb.check.rule_present"),)
        )
    line = Check(
        UDEV_NAME, False, "display_usb.check.rule_missing", hint_code="display_usb.check.rule_hint"
    )
    command = CopyValue(Message("display_usb.setup.udev.command"), rule.command)
    return StepOutcome(ok=False, lines=(line,), values=(command,))


async def wait_board(ctx: SetupContext) -> WaitOutcome:
    """Done once the board is connected with nothing in the way; until then `doctor`'s line (no
    line while `health` is not current)."""
    entry = _board(ctx)
    if entry is None:
        return WaitOutcome(done=False)
    if entry.state == "disabled":
        line = Check(
            "check_name.display_usb",
            False,
            "check.usb_disabled",
            hint_code="display_usb.setup.board.enable",
        )
        return WaitOutcome(done=False, line=line)
    return WaitOutcome(done=_works(entry), line=display_usb_line(entry, ctx.platform.serial))


# --- firmware ------------------------------------------------------------------------------------


def _flasher(ctx: SetupContext) -> FirmwareFlasher:
    """The daemon's flasher (it serves the firmware steps only when it has one)."""
    if not isinstance(ctx.state, FirmwareFlasher):
        raise RuntimeError("no firmware flasher")  # the step's line: check.setup_failed
    return ctx.state


def _board_firmware(ctx: SetupContext) -> str | None:
    """The version the connected board reports, or None."""
    entry = _board(ctx)
    if entry is None or entry.state != "connected":
        return None
    return entry.firmware


def _current(ctx: SetupContext, flasher: FirmwareFlasher) -> bool:
    return _board_firmware(ctx) == flasher.firmware.version


def _versions_line(ctx: SetupContext, flasher: FirmwareFlasher) -> Check:
    board = _board_firmware(ctx)
    params: dict[str, Param] = {
        "board": board if board is not None else Message("display_usb.check.firmware_no_answer"),
        "bundle": flasher.firmware.version,
    }
    ok = board == flasher.firmware.version
    return Check(FIRMWARE_NAME, ok, "display_usb.check.firmware_versions", params)


async def firmware_versions(ctx: SetupContext) -> StepOutcome:
    """The board's version next to the bundle's (✔ when they are equal)."""
    return StepOutcome(ok=True, lines=(_versions_line(ctx, _flasher(ctx)),))


async def start_flash(ctx: SetupContext) -> StepOutcome:
    """Starts the flash on the board's port (the connected board's, else the only candidate);
    nothing to do when the board already has the bundle's version."""
    flasher = _flasher(ctx)
    started = Check(FIRMWARE_NAME, True, "display_usb.check.flash_started")
    if flasher.state == "flashing":
        return StepOutcome(ok=True, lines=(started,))
    if _current(ctx, flasher):
        line = Check(FIRMWARE_NAME, True, "display_usb.check.firmware_current")
        return StepOutcome(ok=True, lines=(line,))
    entry = _board(ctx)
    if entry is not None and entry.state == "connected" and entry.port is not None:
        port = entry.port
    else:
        serial = ctx.platform.serial
        if serial is None:
            params: dict[str, Param] = {"capability": str(Capability.SerialPorts)}
            line = Check(FIRMWARE_NAME, False, "check.no_capability", params)
            return StepOutcome(ok=False, lines=(line,))
        candidates = await asyncio.to_thread(serial.candidates)  # reads sysfs or the registry
        if not candidates:
            line = Check(FIRMWARE_NAME, False, "display_usb.check.flash_no_port")
            return StepOutcome(ok=False, lines=(line,))
        if len(candidates) > 1:
            line = Check(FIRMWARE_NAME, False, "display_usb.check.flash_several_ports")
            return StepOutcome(ok=False, lines=(line,))
        port = str(candidates[0].path)
    flasher.start(port)  # False only while flashing: started all the same
    return StepOutcome(ok=True, lines=(started,))


async def wait_flash(ctx: SetupContext) -> WaitOutcome:
    """The flash's progress; done once the board reports the bundle's version (or had it)."""
    flasher = _flasher(ctx)
    version = flasher.firmware.version
    progress = Check(
        FIRMWARE_NAME, True, "display_usb.check.flash_progress", {"percent": flasher.progress}
    )
    match flasher.state:
        case "flashing":
            return WaitOutcome(done=False, line=progress)
        case "failed":
            error: Param = flasher.error or ""
            if flasher.error is None and flasher.exit_code is not None:
                error = Message("display_usb.check.flash_exit_code", {"code": flasher.exit_code})
            params: dict[str, Param] = {"error": error}
            line = Check(FIRMWARE_NAME, False, "display_usb.check.flash_failed", params)
            return WaitOutcome(done=False, line=line)
        case "done":
            if _current(ctx, flasher):
                line = Check(
                    FIRMWARE_NAME, True, "display_usb.check.flash_done", {"version": version}
                )
                return WaitOutcome(done=True, line=line)
            finished = flasher.finished_at if flasher.finished_at is not None else math.inf
            if ctx.clock.monotonic() - finished >= BOARD_REPORT_S:
                line = Check(FIRMWARE_NAME, False, "display_usb.check.flash_no_new_version")
                return WaitOutcome(done=False, line=line)
            return WaitOutcome(done=False, line=progress)  # the board is restarting
        case _:
            if _current(ctx, flasher):
                line = Check(FIRMWARE_NAME, True, "display_usb.check.firmware_current")
                return WaitOutcome(done=True, line=line)
            return WaitOutcome(done=False, line=_versions_line(ctx, flasher))


# --- the wizards ---------------------------------------------------------------------------------


def board_setup(firmware: bool) -> SetupSpec:
    """The board wizard; with `firmware` (an installed bundle with a firmware image) the steps
    that flash it."""
    if not firmware:
        return SetupSpec(steps=(CheckStep("udev", check_udev), WaitStep("board", wait_board)))
    return SetupSpec(
        steps=(
            CheckStep("udev", check_udev),
            InfoStep("firmware", values=firmware_versions),
            ActionStep("flash", start_flash, button="display_usb.setup.flash.button"),
            WaitStep("flashing", wait_flash, interval_s=1.0),
            WaitStep("board", wait_board),
        )
    )


BOARD_SETUP = board_setup(False)

CORE_SETUPS: dict[str, SetupSpec] = {"display_usb": BOARD_SETUP}


def core_setups(*, firmware: bool) -> dict[str, SetupSpec]:
    """The core wizards as the daemon serves them: `CORE_SETUPS`, the board wizard with the
    firmware steps when the daemon has firmware to flash."""
    setups = dict(CORE_SETUPS)
    if firmware:
        setups["display_usb"] = board_setup(True)
    return setups
