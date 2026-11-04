"""An inert `TrayIcon` for tests: no bus, no icon.

`tests/helpers/guards_linux.py` puts it in place of the `LinuxTray` factory of
`zerknij.platform.linux`, so `linux_platform()` (also in `make_daemon` and `doctor` tests) never
connects to a session bus.
"""

import asyncio
from collections.abc import Callable

from zerknij.platform.tray import TrayCommand, TrayState


class InertTray:
    """`run` waits until cancelled, `show` records, `host_problem` is None."""

    def __init__(self, *, bus_address: str | None = None, pid: int | None = None) -> None:
        self.bus_address = bus_address
        self.shown: list[TrayState] = []

    async def run(self, on_command: Callable[[TrayCommand], None]) -> None:
        await asyncio.Event().wait()

    def show(self, state: TrayState) -> None:
        self.shown.append(state)

    async def host_problem(self) -> str | None:
        return None
