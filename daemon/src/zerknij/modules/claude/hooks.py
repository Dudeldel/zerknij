"""Claude Code hooks in `settings.json` (spec §7.12): `zerknij claude-hooks install|uninstall`.

`settings.json` is the file the user works in every day and which Claude Code writes itself. Its
editing (validation, backup, atomic write, messages without the file content: `env` may hold
secrets) is `core/hook_files.py`; here are Claude's events, entry, script and command.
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
from zerknij.core.modules import CommandContext, CommandSpec

__all__ = [
    "CLAUDE_HOOKS_COMMAND",
    "HOOK_EVENTS",
    "HOOK_URL_PATH",
    "HooksError",
    "InstallResult",
    "UninstallResult",
    "hook_command",
    "hook_script",
    "hook_url",
    "install",
    "installed_events",
    "load_settings",
    "run_claude_hooks",
    "uninstall",
]

HOOK_EVENTS: tuple[str, ...] = (
    "SessionStart",
    "UserPromptSubmit",
    "Notification",
    "PostToolUse",
    "Stop",
    "SessionEnd",
)
HOOK_URL_PATH = "/hooks/claude"


def hook_url(client_url: str) -> str:
    """Address the hook script posts to, from the daemon's address for local clients."""
    return f"{client_url}{HOOK_URL_PATH}"


def hook_command(script: Path) -> str:
    """Command of the hook entry; `install` and `uninstall` recognize our entry by it."""
    return shlex.quote(str(script))


def hook_script(token_file: Path, url: str) -> str:
    token = shlex.quote(str(token_file))
    return (
        "#!/bin/sh\n"
        "# Claude Code hook for the Zerknij daemon (spec §7.12),"
        " from `zerknij claude-hooks install`.\n"
        # `-q` (first option) skips ~/.curlrc, and `--noproxy '*'` skips proxies from environment
        # variables: the hook body (prompt, tool output) and the token go only to the daemon.
        "curl -q --noproxy '*' -s -m 1 -X POST"
        f' -H "Authorization: Bearer $(cat {token} 2>/dev/null)"'
        " -H 'Content-Type: application/json' --data-binary @- "
        f"{shlex.quote(url)} >/dev/null 2>&1; exit 0\n"
    )


def _is_ours(command: str) -> hook_files.IsOurs:
    """Our hook object: the same command under any event."""

    def is_ours(_event: str, hook: object) -> bool:
        return (
            isinstance(hook, dict)
            and hook.get("type") == "command"
            and hook.get("command") == command
        )

    return is_ours


def load_settings(settings_file: Path) -> dict[str, Any]:
    """`settings.json` document after validation; a missing file is `{}`."""
    return hook_files.load_hooks(settings_file)


def installed_events(document: dict[str, Any], command: str) -> frozenset[str]:
    """Events that already have our hook object (any events, not just the six)."""
    return hook_files.installed_events(document, _is_ours(command))


def install(
    settings_file: Path, script_file: Path, *, token_file: Path, url: str, now: datetime
) -> InstallResult:
    command = hook_command(script_file)
    entry = {"type": "command", "command": command}
    return hook_files.install(
        settings_file,
        script_file,
        script_content=hook_script(token_file, url),
        entries={event: entry for event in HOOK_EVENTS},
        is_ours=_is_ours(command),
        now=now,
    )


def uninstall(settings_file: Path, script_file: Path, *, now: datetime) -> UninstallResult:
    """Removes our entries. The script stays: §7.12 only talks about entries."""
    return hook_files.uninstall(
        settings_file, script_file, is_ours=_is_ours(hook_command(script_file)), now=now
    )


# --- the `claude-hooks` command ---

RELOAD_NOTE = "Działające sesje Claude Code wczytają zmianę same (`/hooks` pokazuje wpisy)."


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("operation", choices=["install", "uninstall"])


def run_claude_hooks(args: argparse.Namespace, ctx: CommandContext) -> int:
    settings = paths.claude_settings_file()
    # Absolute paths, because Claude Code runs the hook in the session directory.
    script = paths.claude_hook_script().absolute()
    token_file = paths.api_token_file().absolute()
    try:
        if args.operation == "install":
            installed = install(
                settings,
                script,
                token_file=token_file,
                url=hook_url(ctx.client_url()),
                now=datetime.now(),
            )
            _report_install(installed, settings, script, token_file)
        else:
            _report_uninstall(uninstall(settings, script, now=datetime.now()), settings)
    except HooksError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def _report_install(result: InstallResult, settings: Path, script: Path, token_file: Path) -> None:
    if result.added_events:
        print(f"Dodano hooki Zerknij w {settings}: {', '.join(result.added_events)}")
    else:
        print(f"Hooki Zerknij już zainstalowane w {settings}")
    if result.backup is not None:
        print(f"Kopia poprzedniej wersji: {result.backup}")
    print(f"Skrypt hooka: {script}" + (" (zapisany)" if result.script_changed else ""))
    if not token_file.exists():
        print(
            f"Uwaga: brak {token_file}; hook zacznie działać po pierwszym `zerknij run`",
            file=sys.stderr,
        )
    if result.settings_changed:
        print(RELOAD_NOTE)


def _report_uninstall(result: UninstallResult, settings: Path) -> None:
    if not result.removed:
        print(f"Brak hooków Zerknij w {settings}")
        return
    print(f"Usunięto wpisy hooków Zerknij z {settings}: {result.removed}")
    if result.backup is not None:
        print(f"Kopia poprzedniej wersji: {result.backup}")
    print(RELOAD_NOTE)


CLAUDE_HOOKS_COMMAND = CommandSpec(
    name="claude-hooks",
    help="dodaj lub usuń hooki Claude Code (§7.12)",
    configure=_configure,
    run=run_claude_hooks,
)
