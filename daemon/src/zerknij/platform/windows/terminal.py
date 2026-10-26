"""Windows Terminal tabs marked with the `ZERKNIJ_TAB` statement (spec §10.1, decision 1).

`open_tabs` launches `wt.exe -w 0 new-tab …` through the launcher (`terminal_logic.wt_argv`), so
the tabs open in the most recently used Windows Terminal window, or in a new one. A tab's shell is
a `powershell.exe` whose parent is `WindowsTerminal.exe` (live check LWT2), and its marker is read
from its command line, so `running_markers` needs no access to other processes' environment.

Command lines are the user's own commands: apart from the markers found, nothing from them leaves
`running_markers`, neither to the result nor to the log.
"""

import sys

assert sys.platform == "win32"

import os
from collections.abc import Callable, Iterable, Sequence
from typing import Any

import psutil

from zerknij.platform.launcher import AppLauncher
from zerknij.platform.terminal import TerminalTabSpec
from zerknij.platform.windows import terminal_logic
from zerknij.platform.windows.launcher_logic import same_process, same_user

TERMINAL_PROCESS = "WindowsTerminal.exe"


class WindowsTerminal:
    """Windows Terminal launched through `launcher`; tab shells found in `processes` (the
    `psutil.process_iter` shape) among the current user's processes."""

    program = terminal_logic.WT

    def __init__(
        self,
        launcher: AppLauncher,
        *,
        processes: Callable[..., Iterable[Any]] = psutil.process_iter,
    ) -> None:
        self._launcher = launcher
        self._processes = processes

    async def open_tabs(self, tabs: Sequence[tuple[TerminalTabSpec, str]]) -> None:
        await self._launcher.launch(terminal_logic.wt_argv(tabs))

    def running_markers(self, prefix: str) -> set[str]:
        """Markers starting with `prefix` of the current user's tab shells.

        A process that vanished or is out of reach is skipped; a failure listing the processes
        raises OSError (without the list we cannot tell which tabs are missing).
        """
        user = os.environ.get("USERNAME", "")
        try:
            processes = list(self._processes(["name", "username"]))
        except psutil.Error as exc:
            raise OSError(f"psutil: {type(exc).__name__}") from None
        found: set[str] = set()
        for process in processes:
            info = process.info
            name = info.get("name")
            if not name or not same_process(name, terminal_logic.SHELL):
                continue
            if not same_user(info.get("username"), user):
                continue
            try:
                marker = terminal_logic.markers_in(process.cmdline(), prefix)
                if marker is None or not _from_terminal(process):
                    continue
            except psutil.Error:  # NoSuchProcess, AccessDenied, ZombieProcess
                continue
            found.add(marker)
        return found


def _from_terminal(process: Any) -> bool:
    """Whether the process's parent is Windows Terminal (`parent()` checks that the parent's pid
    was not reused)."""
    parent = process.parent()
    return parent is not None and same_process(parent.name(), TERMINAL_PROCESS)
