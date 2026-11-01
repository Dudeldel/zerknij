"""Terminal windows with marked tabs for the `terminal` macro step (spec §10.1, decision 1).

Each tab carries a marker that the terminal implementation can find again later, so a repeated
macro opens only the tabs that are missing.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class TerminalTabSpec:
    """One tab: its working directory and an optional command (a shell stays after it)."""

    cwd: Path
    command: str | None = None


class Terminal(Protocol):
    program: str
    """The terminal program (the doctor checks it in the login shell's `PATH`)."""

    async def open_tabs(self, tabs: Sequence[tuple[TerminalTabSpec, str]]) -> None:
        """Opens `(tab, marker)` tabs in order; raises LaunchError.

        On Linux they open in one new window, on Windows in the most recently used Windows
        Terminal window (a new one when none is open).
        """
        ...

    def running_markers(self, prefix: str) -> set[str]:
        """Markers starting with `prefix` of the user's open tabs; blocking (callers use a thread).

        Raises OSError when the search itself fails.
        """
        ...
