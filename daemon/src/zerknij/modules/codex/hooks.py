"""Codex CLI hooks in `hooks.json`: `zerknij codex-hooks install|uninstall`.

`hooks.json` is a file the user may edit too. Its editing (validation, backup, atomic write,
messages without the file content) is `core/hook_files.py`; here are Codex's entries, script and
command. Each event gets its own command (the script followed by the event name), so the script
knows when to print `{}`: Codex expects JSON on stdout from `Stop` only.

zerknij never writes hook trust: the user accepts the hooks in Codex's `/hooks`.
"""

import argparse
import shlex
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from zerknij import paths
from zerknij.core import hook_files
from zerknij.core.hook_files import HooksError, InstallResult, UninstallResult
from zerknij.core.modules import CommandContext, CommandSpec, ModuleConfigError
from zerknij.modules.codex.config import CODEX_SECTION
from zerknij.modules.codex.routes import HOOK_PATH
from zerknij.modules.codex.sessions_logic import HOOK_EVENTS

__all__ = [
    "CODEX_HOOKS_COMMAND",
    "HOOK_EVENTS",
    "HOOK_TIMEOUT_S",
    "HooksError",
    "InstallResult",
    "UninstallResult",
    "hook_command",
    "hook_script",
    "hook_url",
    "hooks_file",
    "install",
    "installed_events",
    "load_hooks",
    "uninstall",
]

HOOK_TIMEOUT_S = 5


def hooks_file(codex_home: Path) -> Path:
    return codex_home / "hooks.json"


def hook_url(client_url: str) -> str:
    """Address the hook script posts to, from the daemon's address for local clients."""
    return f"{client_url}{HOOK_PATH}"


def hook_command(script: Path, event: str) -> str:
    """Command of the hook entry for `event`; `install` and `uninstall` recognize ours by it."""
    return f"{shlex.quote(str(script))} {event}"


def hook_script(token_file: Path, url: str) -> str:
    token = shlex.quote(str(token_file))
    return (
        "#!/bin/sh\n"
        "# Codex hook for the Zerknij daemon, from `zerknij codex-hooks install`.\n"
        # `-q` (first option) skips ~/.curlrc, and `--noproxy '*'` skips proxies from environment
        # variables: the hook body (prompt, tool input) and the token go only to the daemon.
        "curl -q --noproxy '*' -s -m 1 -X POST"
        f' -H "Authorization: Bearer $(cat {token} 2>/dev/null)"'
        " -H 'Content-Type: application/json' --data-binary @- "
        f"{shlex.quote(url)} >/dev/null 2>&1\n"
        "# Codex expects JSON on stdout from Stop and accepts nothing from the other events.\n"
        "if [ \"$1\" = Stop ]; then printf '{}\\n'; fi\n"
        "exit 0\n"
    )


def _entry(script: Path, event: str) -> dict[str, Any]:
    # A dict of its own per event: room for a `command_windows` key later.
    return {"type": "command", "command": hook_command(script, event), "timeout": HOOK_TIMEOUT_S}


def _is_ours(script: Path) -> hook_files.IsOurs:
    """Our hook object: a command hook with our command for that very event."""

    def is_ours(event: str, hook: object) -> bool:
        return (
            isinstance(hook, dict)
            and hook.get("type") == "command"
            and hook.get("command") == hook_command(script, event)
        )

    return is_ours


def load_hooks(path: Path) -> dict[str, Any]:
    """`hooks.json` document after validation; a missing file is `{}`."""
    return hook_files.load_hooks(path)


def installed_events(document: dict[str, Any], script: Path) -> frozenset[str]:
    """Events that already have our hook object."""
    return hook_files.installed_events(document, _is_ours(script))


def install(
    hooks_path: Path, script: Path, *, token_file: Path, url: str, now: datetime
) -> InstallResult:
    """Adds our entry for each of the seven events that lacks it, and writes the script.

    An entry already there is left as it is (also its `timeout`): rewriting it would change its
    hash and make Codex ask for trust again.
    """
    return hook_files.install(
        hooks_path,
        script,
        script_content=hook_script(token_file, url),
        entries={event: _entry(script, event) for event in HOOK_EVENTS},
        is_ours=_is_ours(script),
        now=now,
    )


def uninstall(hooks_path: Path, script: Path, *, now: datetime) -> UninstallResult:
    """Removes our entries and then the script."""
    return hook_files.uninstall(
        hooks_path, script, is_ours=_is_ours(script), now=now, remove_script=True
    )


# --- the `codex-hooks` command ---

TRUST_NOTE = (
    "Zaufaj hookom w Codex: uruchom codex, wpisz /hooks i zaakceptuj hooki Zerknij.\n"
    "Do tego czasu Codex je pomija, a zerknij doctor pokazuje ✘ przy „codex: zaufanie hooków”."
)


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("operation", choices=["install", "uninstall"])


def _hooks_path(ctx: CommandContext) -> Path:
    """From the `codex` section's `home()` when the section exists, else `paths.codex_home()`
    (also without a config file). Raises `ModuleConfigError` for an invalid config: its section
    may move the file, so guessing could edit the wrong one.
    """
    codex = None
    if paths.config_file().exists():
        codex = ctx.load_config().section(CODEX_SECTION)
    return hooks_file(codex.home() if codex is not None else paths.codex_home())


def run_codex_hooks(args: argparse.Namespace, ctx: CommandContext) -> int:
    try:
        hooks_path = _hooks_path(ctx)
    except ModuleConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    # Absolute paths, because Codex runs the hook in the session directory.
    script = paths.codex_hook_script().absolute()
    token_file = paths.api_token_file().absolute()
    try:
        if args.operation == "install":
            installed = install(
                hooks_path,
                script,
                token_file=token_file,
                url=hook_url(ctx.client_url()),
                now=datetime.now(),
            )
            _report_install(installed, hooks_path, script, token_file)
        else:
            _report_uninstall(uninstall(hooks_path, script, now=datetime.now()), hooks_path, script)
    except HooksError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def _report_install(
    result: InstallResult, hooks_path: Path, script: Path, token_file: Path
) -> None:
    if result.added_events:
        print(f"Dodano hooki Zerknij w {hooks_path}: {', '.join(result.added_events)}")
    else:
        print(f"Hooki Zerknij już zainstalowane w {hooks_path}")
    if result.backup is not None:
        print(f"Kopia poprzedniej wersji: {result.backup}")
    print(f"Skrypt hooka: {script}" + (" (zapisany)" if result.script_changed else ""))
    if not token_file.exists():
        print(
            f"Uwaga: brak {token_file}; hook zacznie działać po pierwszym `zerknij run`",
            file=sys.stderr,
        )
    print(TRUST_NOTE)


def _report_uninstall(result: UninstallResult, hooks_path: Path, script: Path) -> None:
    if result.removed:
        print(f"Usunięto wpisy hooków Zerknij z {hooks_path}: {result.removed}")
        if result.backup is not None:
            print(f"Kopia poprzedniej wersji: {result.backup}")
    else:
        print(f"Brak hooków Zerknij w {hooks_path}")
    if result.script_removed:
        print(f"Usunięto skrypt {script}")


CODEX_HOOKS_COMMAND = CommandSpec(
    name="codex-hooks",
    help="dodaj lub usuń hooki Codex",
    configure=_configure,
    run=run_codex_hooks,
)
