"""`gnome-terminal` tabs marked with the `ZERKNIJ_TAB` variable (spec §10.1, decision 1).

Each tab of a `terminal` step gets a `<macro>/<step>/<tab>` marker in the shell environment.
The marker survives `exec bash` and is inherited by programs in the tab, so when a macro is
repeated the daemon looks for it in `/proc/<pid>/environ` of the tab shells (children of
`gnome-terminal-server`) and opens only the missing tabs.

The contents of `environ` are other people's environment variables (also secrets): apart from
the markers found, nothing from it leaves `running_markers`, neither to the result nor to the log.
"""

import sys

assert sys.platform == "linux"

import os
import shlex
from collections.abc import Sequence
from pathlib import Path

from zerknij.platform.launcher import AppLauncher
from zerknij.platform.terminal import TerminalTabSpec

GNOME_TERMINAL = "gnome-terminal"
MARKER_ENV = "ZERKNIJ_TAB"
# `comm` of the `gnome-terminal-server` process: the kernel truncates the name to 15 characters.
TERMINAL_SERVER_COMM = b"gnome-terminal-"

_MARKER_ENTRY = f"{MARKER_ENV}=".encode()
_READ_CHUNK = 64 * 1024


def tab_argv(tab: TerminalTabSpec, marker: str) -> list[str]:
    """Tab command: a marker in the environment, then the shell.

    `bash -ic` reads `.bashrc` (nvm), and `exec bash` leaves a shell after the program closes.
    A newline instead of `; ` (decision 7): `exec bash` also works after a command ending in `&`
    or `;` and after a `#` comment. The config does not allow a newline in `command` itself.
    """
    prefix = ["env", f"{MARKER_ENV}={marker}", "bash"]
    if tab.command is None:
        return prefix
    return [*prefix, "-ic", f"{tab.command}\nexec bash"]


def terminal_argv(tabs: Sequence[tuple[TerminalTabSpec, str]]) -> list[str]:
    """One new window with tabs in the given order (form confirmed in K2, GT 3.44).

    `--command` works per tab; GNOME Terminal splits the string through `g_shell_parse_argv`,
    which understands `shlex.join` quoting (single quotes and `'"'"'`).
    """
    if not tabs:
        raise ValueError("terminal_argv: brak kart")
    argv = [GNOME_TERMINAL]
    for position, (tab, marker) in enumerate(tabs):
        argv += [
            "--window" if position == 0 else "--tab",
            f"--working-directory={tab.cwd}",
            f"--command={shlex.join(tab_argv(tab, marker))}",
        ]
    return argv


def _read_all(fd: int) -> bytes:
    chunks: list[bytes] = []
    while chunk := os.read(fd, _READ_CHUNK):
        chunks.append(chunk)
    return b"".join(chunks)


def _read_at(dir_fd: int, name: str) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC, dir_fd=dir_fd)
    try:
        return _read_all(fd)
    finally:
        os.close(fd)


def _parent_pid(stat: bytes) -> str | None:
    """The `ppid` field from `/proc/<pid>/stat`: `pid (comm) state ppid ...`.

    `comm` may contain spaces and `)`, so fields are counted from the last `)`.
    """
    fields = stat[stat.rfind(b")") + 1 :].split()
    if len(fields) < 2 or not fields[1].isdigit():
        return None
    return fields[1].decode("ascii")


def _comm(root: Path, pid: str) -> bytes | None:
    try:
        fd = os.open(root / pid / "comm", os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        return _read_all(fd).rstrip(b"\n")
    except OSError:
        return None
    finally:
        os.close(fd)


def _tab_shell_environ(
    directory: str, root: Path, uid: int, parents: dict[str, bytes | None]
) -> bytes | None:
    """`environ` of a tab shell owned by `uid`; `None` for any other process.

    A tab shell is a direct child of `gnome-terminal-server` (decision 6), so programs that
    survived a closed tab do not count as a tab. The process directory is opened once, and
    `fstat`, `stat` and `environ` go through the same descriptor: when the process vanishes and
    its pid is taken by another process, the read ends with an error instead of returning the
    environment of the new (possibly foreign) process. `parents` is a memory of parents' `comm`
    for one scan.
    """
    dir_fd = os.open(root / directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        if os.fstat(dir_fd).st_uid != uid:
            return None
        parent = _parent_pid(_read_at(dir_fd, "stat"))
        if parent is None:
            return None
        if parent not in parents:
            parents[parent] = _comm(root, parent)
        if parents[parent] != TERMINAL_SERVER_COMM:
            return None
        return _read_at(dir_fd, "environ")
    finally:
        os.close(dir_fd)


def running_markers(prefix: str, *, proc: Path, uid: int) -> set[str]:
    """`ZERKNIJ_TAB` markers starting with `prefix` in the user's tab shells.

    Only processes of `uid` whose parent has `comm` `gnome-terminal-` count (decision 6).
    A read error of a single process (vanished, no permission, zombie) skips it. An error
    listing the process directory itself goes further: without it we cannot tell what is missing.
    """
    found: set[str] = set()
    parents: dict[str, bytes | None] = {}
    with os.scandir(proc) as entries:
        names = [entry.name for entry in entries if entry.name.isascii() and entry.name.isdigit()]
    for name in names:
        try:
            environ = _tab_shell_environ(name, proc, uid, parents)
        except OSError:  # FileNotFoundError, PermissionError, ProcessLookupError and the rest
            continue
        if environ is None:
            continue
        for entry in environ.split(b"\0"):
            if not entry.startswith(_MARKER_ENTRY):
                continue
            value = entry[len(_MARKER_ENTRY) :].decode("utf-8", errors="ignore")
            if value.startswith(prefix):
                found.add(value)
    return found


class LinuxTerminal:
    """`gnome-terminal` launched through `launcher`; tabs found in `proc` among `uid`'s processes
    (`None`: the current user).
    """

    program = GNOME_TERMINAL

    def __init__(
        self, launcher: AppLauncher, *, proc: Path = Path("/proc"), uid: int | None = None
    ) -> None:
        self._launcher = launcher
        self._proc = proc
        self._uid = uid

    async def open_tabs(self, tabs: Sequence[tuple[TerminalTabSpec, str]]) -> None:
        await self._launcher.launch(terminal_argv(tabs))

    def running_markers(self, prefix: str) -> set[str]:
        uid = os.getuid() if self._uid is None else self._uid
        return running_markers(prefix, proc=self._proc, uid=uid)
