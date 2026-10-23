"""The "ekran USB" line of the board's link state (`health.display_usb`), shared by `zerknij doctor`
(from the daemon's API) and the settings panel's board wizard (from the daemon's own store)."""

from zerknij.core.checks import Check
from zerknij.core.clock import TZ
from zerknij.core.i18n import Param
from zerknij.platform.serial import SerialPorts
from zerknij.sources.health import DisplayUsbHealth
from zerknij.usblink.link import safe_firmware

__all__ = ["MISSING", "display_usb_line"]

# A value the line cannot show (as `doctor` prints it).
MISSING = "—"


def display_usb_line(entry: DisplayUsbHealth, serial: SerialPorts | None) -> Check:
    """The "ekran USB" line of `health.display_usb`."""
    # `port` and `firmware` come from the daemon's response and reach the terminal: only a known
    # shape (without serial ports on the platform, none).
    port = MISSING
    if entry.port and serial is not None and serial.looks_like_port(entry.port):
        port = entry.port
    if entry.problem == "permission":
        # With `connected` the `port` field is the port of the connected board, not the one without
        # access.
        shown = port if entry.state != "connected" else MISSING
        return Check("check_name.display_usb", False, "check.usb_permission", {"port": shown})
    if entry.problem == "version":
        return Check("check_name.display_usb", False, "check.usb_version")
    if entry.state == "disabled":
        return Check("check_name.display_usb", True, "check.usb_disabled")
    if entry.state == "searching":
        return Check("check_name.display_usb", True, "check.usb_searching")
    params: dict[str, Param] = {"port": port, "firmware": safe_firmware(entry.firmware) or MISSING}
    if entry.since is not None:
        params["since"] = entry.since.astimezone(TZ).strftime("%H:%M")
        return Check("check_name.display_usb", True, "check.usb_connected_since", params)
    return Check("check_name.display_usb", True, "check.usb_connected", params)
