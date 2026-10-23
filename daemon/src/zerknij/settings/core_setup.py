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
"""

import asyncio

from pydantic import ValidationError

from zerknij.core.checks import Check
from zerknij.core.i18n import Message, Param
from zerknij.core.setup import (
    CheckStep,
    CopyValue,
    SetupContext,
    SetupSpec,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.core.topics import TopicStatus
from zerknij.platform.base import Capability
from zerknij.sources.health import DisplayUsbHealth
from zerknij.usblink.status import display_usb_line

__all__ = ["BOARD_SETUP", "CORE_SETUPS", "check_udev", "wait_board"]

UDEV_NAME = "check_name.usb_udev"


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


BOARD_SETUP = SetupSpec(steps=(CheckStep("udev", check_udev), WaitStep("board", wait_board)))

CORE_SETUPS: dict[str, SetupSpec] = {"display_usb": BOARD_SETUP}
