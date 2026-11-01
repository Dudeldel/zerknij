"""Launching the user's applications and checking their processes (spec §9, §10.1, D12).

`LaunchError` and `ProcessCheckError` messages go to action responses, so implementations build
them only from constants, the program name and exit codes.
"""

from collections.abc import Mapping, Sequence
from typing import Protocol


class LaunchError(Exception):
    """Failed to launch the program; a human-readable message.

    Built only from constants, the program name and the exit code (it goes into the action
    response).
    """


class ProcessCheckError(Exception):
    """Could not determine whether the process is running; `message` only from constants and the
    exit code.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class AppLauncher(Protocol):
    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        """Starts a program that outlives the daemon; returns once it is known whether it started.

        `env` is added to the daemon's environment (`None`: inherit unchanged); `login_shell` finds
        the program with the `PATH` of the user's login shell. Raises LaunchError, and ValueError
        for an empty `argv`.
        """
        ...

    async def is_running(self, name: str) -> bool:
        """Whether a process of the user with exactly this name runs; raises ProcessCheckError."""
        ...

    def process_names(self) -> set[str]:
        """Names of the user's processes (a hint for the `skip_if_running` name)."""
        ...

    def browser_command(self) -> list[str] | None:
        """The browser that opens URLs (the program and its fixed arguments); `None`: none found."""
        ...

    async def service_path(self) -> str | None:
        """`PATH` of the user service manager (the service launches with it); `None` if unknown."""
        ...

    async def program_problem(self, program: str, path: str) -> str | None:
        """`None` when a login shell with `PATH` equal to `path` finds `program`, else a problem
        text.
        """
        ...
