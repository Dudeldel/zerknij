"""Hook forwarder scripts of the agent modules (Claude Code, Codex): the script that posts a
hook's input to the daemon, its file name and the command a hook entry runs.

A neutral dispatch like `platform/paths.py`: a `sh` script with `curl` on Linux, a PowerShell
script on Windows (W14). The command that runs it depends on the shell the host runs hook commands
in (`hook_command`, `native_hook_command`).
"""

import sys
from pathlib import Path
from types import ModuleType


def _backend() -> ModuleType:
    if sys.platform.startswith("linux"):
        from zerknij.platform.linux import hook_script

        return hook_script
    if sys.platform == "win32":
        from zerknij.platform.windows import hook_script as windows_hook_script

        return windows_hook_script
    raise RuntimeError(f"Nieobsługiwana platforma: {sys.platform}")


def script_name(stem: str) -> str:
    """File name of a forwarder script: `<stem>.sh` on Linux, `<stem>.ps1` on Windows."""
    result: str = _backend().script_name(stem)
    return result


def forwarder_script(
    token_file: Path,
    url: str,
    *,
    title: str,
    braces_for: str | None = None,
    braces_note: str | None = None,
) -> str:
    """The script: posts its stdin unchanged to `url` with the token read from `token_file`, no
    proxy, a 1 s timeout, every error swallowed, exit code 0. With `braces_for` it prints `{}`
    when its first argument equals it (`braces_note` explains why, as a comment); `title` is the
    comment at its top.
    """
    result: str = _backend().forwarder_script(
        token_file, url, title=title, braces_for=braces_for, braces_note=braces_note
    )
    return result


def hook_command(script: Path, *args: str) -> str:
    """The command of a hook entry that runs `script` with `args`, for a host that runs hook
    commands in a POSIX shell: `sh` on Linux, Git Bash on Windows (Claude Code, W14)."""
    result: str = _backend().hook_command(script, *args)
    return result


def native_hook_command(script: Path, *args: str) -> str:
    """The command of a hook entry that runs `script` with `args`, for a host that runs hook
    commands in the system's own shell: `sh` on Linux, Windows PowerShell on Windows (Codex,
    W15)."""
    result: str = _backend().native_hook_command(script, *args)
    return result


def required_programs() -> tuple[str, ...]:
    """Programs the script needs on `PATH` (`doctor` checks them)."""
    result: tuple[str, ...] = _backend().required_programs()
    return result
