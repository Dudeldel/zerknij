"""Windows Terminal tab decisions without the Windows API: the marker, the `wt.exe` argv and its
quoting, and finding the marker in a shell's command line; tested on every system.

Each tab runs `powershell -NoExit -Command "$env:ZERKNIJ_TAB='<marker>'; <command>"`: the marker
is set in the shell's environment (programs in the tab inherit it), and the daemon finds the tab
again by the marker statement at the start of the shell's `-Command` argument (live check LWT2:
`psutil` shows it verbatim).

Quoting (live check LWT1, Windows Terminal 1.24): `wt` splits every argument at a `;` (`\\;` keeps
it and arrives as `;`), and then joins the shell's arguments into its command line again, putting
quotes around an argument that contains a space without escaping anything inside it. The shell's
arguments are therefore escaped for the shell's own parse (MSVC rules) first, and every argument
after `-w 0` gets `\\;` for `;` last.
"""

import re
from collections.abc import Sequence
from pathlib import PureWindowsPath

from zerknij.platform.terminal import TerminalTabSpec

WT = "wt.exe"
SHELL = "powershell"
MARKER_VARIABLE = "ZERKNIJ_TAB"

_MARKER = r"[A-Za-z0-9_./-]+"
_MARKER_RE = re.compile(_MARKER)
# The statement `marker_statement` writes, at the start of the `-Command` argument.
_STATEMENT_RE = re.compile(rf"\$env:{MARKER_VARIABLE}='({_MARKER})'(?:;|\Z)")


def marker_statement(marker: str) -> str:
    """The PowerShell statement that sets the marker; `ValueError` for a marker outside
    `[A-Za-z0-9_./-]+` (it goes into a quoted PowerShell string)."""
    if _MARKER_RE.fullmatch(marker) is None:
        raise ValueError("niepoprawny znacznik karty")
    return f"$env:{MARKER_VARIABLE}='{marker}'"


def tab_argv(tab: TerminalTabSpec, marker: str) -> list[str]:
    """The tab's shell: the marker statement, then the command; `-NoExit` keeps the shell open."""
    script = marker_statement(marker)
    if tab.command is not None:
        script = f"{script}; {tab.command}"
    return [SHELL, "-NoExit", "-Command", script]


def wt_argv(tabs: Sequence[tuple[TerminalTabSpec, str]]) -> list[str]:
    """New tabs in the most recently used Windows Terminal window (`-w 0`), in the given order.

    The title is the last component of the tab's `cwd` (the whole path for a drive root); tabs are
    joined by `;` tokens. `--title` and `-d` take the next token as their value even when it
    starts with `-` or is an option's name (live check LWT4), so they stay separate tokens.
    """
    if not tabs:
        raise ValueError("wt_argv: brak kart")
    argv = [WT, "-w", "0"]
    for position, (tab, marker) in enumerate(tabs):
        if position:
            argv.append(";")
        cwd = str(tab.cwd)
        title = PureWindowsPath(cwd).name or cwd
        argv += ["new-tab", "--title", _wt_arg(title), "-d", _wt_arg(cwd)]
        argv += [_wt_arg(_shell_arg(arg)) for arg in tab_argv(tab, marker)]
    return argv


def markers_in(cmdline: Sequence[str], prefix: str) -> str | None:
    """The marker starting with `prefix` that the statement at the start of the argument after
    the first `-Command` sets; `None` when there is none."""
    try:
        position = list(cmdline).index("-Command")
    except ValueError:
        return None
    if position + 1 >= len(cmdline):
        return None
    match = _STATEMENT_RE.match(cmdline[position + 1])
    if match is None or not match[1].startswith(prefix):
        return None
    return match[1]


def _wt_arg(arg: str) -> str:
    """An argument as `wt` must receive it so that it does not split it at a `;`."""
    return arg.replace(";", "\\;")


def _shell_arg(arg: str) -> str:
    """A shell argument escaped so that it survives `wt` joining it into the shell's command line.

    A quote becomes `\\"` (the backslashes before it doubled); the backslashes at the end are
    doubled only when the argument contains a space, because only then does `wt` add the closing
    quote after them.
    """
    escaped: list[str] = []
    backslashes = 0
    for char in arg:
        if char == "\\":
            backslashes += 1
            continue
        if char == '"':
            escaped.append("\\" * (2 * backslashes + 1) + '"')
        else:
            escaped.append("\\" * backslashes + char)
        backslashes = 0
    trailing = "\\" * backslashes
    return "".join(escaped) + (trailing * 2 if " " in arg else trailing)
