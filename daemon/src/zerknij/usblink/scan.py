"""Finding the display board in sysfs: `ttyACM*` ports of the USB device `303a:1001`.

Names in `/dev/serial/by-id/` carry no VID and PID, so sysfs is the source: from
`class/tty/ttyACMn/device` the USB interface directory, and in the parent directory (the USB
device) `idVendor`, `idProduct`, `busnum` and `devnum`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SYSFS_ROOT = Path("/sys")
DEV_ROOT = Path("/dev")
USB_VID = "303a"
USB_PID = "1001"

_PORT_NAME = re.compile(r"ttyACM(\d+)")


@dataclass(frozen=True)
class PortCandidate:
    """Board port: `path` to open and `device_key` of a single plug-in of the device.

    `device_key` consists of the USB device path in sysfs, `busnum` and `devnum`. The kernel assigns
    a new `devnum` on every plug-in, so replugging gives a new key.
    """

    path: Path
    device_key: str


def find_candidates(
    sysfs_root: Path | None = None, dev_root: Path | None = None
) -> list[PortCandidate]:
    """Board ports in `ttyACM` number order.

    Without arguments it reads `SYSFS_ROOT` and `DEV_ROOT` at call time (tests point them at
    empty directories). Entries with missing files or broken links are skipped.
    """
    sysfs = SYSFS_ROOT if sysfs_root is None else sysfs_root
    dev = DEV_ROOT if dev_root is None else dev_root
    try:
        entries = list((sysfs / "class" / "tty").iterdir())
    except OSError:
        return []
    found: list[tuple[int, PortCandidate]] = []
    for entry in entries:
        match = _PORT_NAME.fullmatch(entry.name)
        if match is None:
            continue
        key = _board_key(entry)
        if key is not None:
            found.append((int(match.group(1)), PortCandidate(dev / entry.name, key)))
    found.sort(key=lambda item: item[0])
    return [candidate for _, candidate in found]


def _board_key(tty_entry: Path) -> str | None:
    """Device key when the port belongs to the board, otherwise `None`."""
    try:
        interface = (tty_entry / "device").resolve(strict=True)
        usb_device = interface.parent
        vendor = _read(usb_device / "idVendor").lower()
        product = _read(usb_device / "idProduct").lower()
        if (vendor, product) != (USB_VID, USB_PID):
            return None
        busnum = _read(usb_device / "busnum")
        devnum = _read(usb_device / "devnum")
    except (OSError, RuntimeError, ValueError):
        # RuntimeError: symlink loop in `resolve` (Python 3.12).
        return None
    if not busnum or not devnum:
        return None
    return f"{usb_device}#{busnum}:{devnum}"


def _read(path: Path) -> str:
    return path.read_text(encoding="ascii").strip()
