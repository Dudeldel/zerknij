"""Wyszukiwanie płytki ekranu w sysfs: porty `ttyACM*` urządzenia USB `303a:1001`.

Nazwy w `/dev/serial/by-id/` nie niosą VID i PID, dlatego źródłem jest sysfs: z
`class/tty/ttyACMn/device` katalog interfejsu USB, a w katalogu nadrzędnym (urządzenie USB)
`idVendor`, `idProduct`, `busnum` i `devnum`.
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
    """Port płytki: `path` do otwarcia i `device_key` jednego wpięcia urządzenia.

    `device_key` składa się ze ścieżki urządzenia USB w sysfs, `busnum` i `devnum`. Jądro nadaje
    nowy `devnum` przy każdym wpięciu, więc ponowne wpięcie daje nowy klucz.
    """

    path: Path
    device_key: str


def find_candidates(
    sysfs_root: Path | None = None, dev_root: Path | None = None
) -> list[PortCandidate]:
    """Porty płytek w kolejności numerów `ttyACM`.

    Bez argumentów czyta `SYSFS_ROOT` i `DEV_ROOT` z chwili wywołania (testy przestawiają je na
    puste katalogi). Wpisy z brakującymi plikami albo zepsutymi dowiązaniami są pomijane.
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
    """Klucz urządzenia, gdy port należy do płytki, inaczej `None`."""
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
        # RuntimeError: pętla dowiązań w `resolve` (Python 3.12).
        return None
    if not busnum or not devnum:
        return None
    return f"{usb_device}#{busnum}:{devnum}"


def _read(path: Path) -> str:
    return path.read_text(encoding="ascii").strip()
