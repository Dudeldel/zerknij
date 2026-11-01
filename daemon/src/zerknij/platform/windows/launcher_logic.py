"""Windows launcher decisions without the Windows API: process names, browser choice, `PATH` and
`cmd.exe` quoting, tested on every system."""

import subprocess
from collections.abc import Mapping, Sequence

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


def merge_env(base: Mapping[str, str], extra: Mapping[str, str]) -> dict[str, str]:
    """`base` with `extra` added; names are the same without case (Windows), `extra` wins."""
    replaced = {name.casefold() for name in extra}
    merged = {name: value for name, value in base.items() if name.casefold() not in replaced}
    merged.update(extra)
    return merged


def same_user(username: str | None, current: str) -> bool:
    """Whether a process's `DOMAIN\\user` (`None`: psutil was denied) is the current user's name.

    Only the name is compared, without case: the domain of a local, Microsoft or Azure AD account
    differs between sources. An unknown (empty) user matches nothing.
    """
    name = (username or "").rpartition("\\")[2]
    return bool(name) and bool(current) and name.casefold() == current.casefold()


def cmd_command(path: str, args: Sequence[str]) -> str:
    """The command line that runs a batch file through `cmd.exe`.

    The whole line goes in one more pair of quotes with `/s`, which strips exactly that pair; with
    plain `/c` cmd strips the outer quotes only by a rule that breaks a path with spaces followed
    by a quoted argument. `/d` skips the AutoRun commands. The caller checks `cmd_safe(args)`.
    """
    return f'cmd.exe /d /s /c "{subprocess.list2cmdline([path, *args])}"'
