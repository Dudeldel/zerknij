"""Windows launcher decisions without the Windows API: process names, browser choice, `PATH` and
`cmd.exe` quoting, tested on every system."""

from collections.abc import Sequence

_EXE = ".exe"
_CMD_SUFFIXES = (".cmd", ".bat")
# Characters `cmd.exe` interprets even inside a quoted argument (or that break the quoting).
_CMD_UNSAFE = frozenset('"&|<>^%!\r\n')


def process_name(exe: str) -> str:
    """The name of a process without `.exe`."""
    return exe[: -len(_EXE)] if exe.lower().endswith(_EXE) else exe


def same_process(name: str, candidate: str) -> bool:
    """Whether two process names are the same, ignoring case and `.exe`."""
    return process_name(name).casefold() == process_name(candidate).casefold()


def pick_browser(chrome: str | None, edge: str | None) -> list[str] | None:
    """The browser command: Chrome, else Edge, else `None`."""
    if chrome:
        return [chrome]
    if edge:
        return [edge]
    return None


def merge_path(machine: str, user: str) -> str:
    """The `PATH` a new process gets: machine entries first, then the user's; empty entries
    dropped."""
    return ";".join(part for part in f"{machine};{user}".split(";") if part)


def needs_cmd(path: str) -> bool:
    """Whether the program is a batch file, which only `cmd.exe` runs."""
    return path.lower().endswith(_CMD_SUFFIXES)


def cmd_safe(args: Sequence[str]) -> bool:
    """Whether the arguments contain nothing `cmd.exe` would interpret (quotes, `&|<>^%!`, line
    breaks)."""
    return not any(char in _CMD_UNSAFE for arg in args for char in arg)
