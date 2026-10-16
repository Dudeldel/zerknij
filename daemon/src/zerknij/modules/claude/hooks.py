"""Claude Code hooks in `settings.json` (spec §7.12): `zerknij claude-hooks install|uninstall`.

`settings.json` is the file the user works in every day and which Claude Code writes itself. Hence
full validation first (an error leaves the file untouched), a backup byte-identical to the original
before writing, an atomic write with a check that the file has not changed since it was read, and
error messages consisting only of the path and a fixed description: `env` may hold secrets.
"""

import argparse
import copy
import itertools
import json
import math
import os
import shlex
import stat
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from zerknij import paths
from zerknij.core.modules import CommandContext, CommandSpec

HOOK_EVENTS: tuple[str, ...] = (
    "SessionStart",
    "UserPromptSubmit",
    "Notification",
    "PostToolUse",
    "Stop",
    "SessionEnd",
)
HOOK_URL_PATH = "/hooks/claude"

SETTINGS_MODE = 0o600
DIR_MODE = 0o700
SCRIPT_MODE = 0o700
BACKUP_TIME_FORMAT = "%Y%m%d-%H%M%S"
# The event name goes into the message only when it looks like a Claude Code hook name.
MAX_EVENT_LABEL = 64
UNCHANGED = "plik bez zmian"
NON_FINITE = "liczba spoza zakresu JSON (NaN albo nieskończoność)"


class HooksError(Exception):
    """Error readable by a human: the path and a fixed description, never the file content."""


@dataclass(frozen=True)
class InstallResult:
    settings_changed: bool
    script_changed: bool
    added_events: tuple[str, ...]
    backup: Path | None


@dataclass(frozen=True)
class UninstallResult:
    settings_changed: bool
    removed: int
    backup: Path | None


@dataclass(frozen=True)
class _Original:
    data: bytes
    mode: int


class _DuplicateKeyError(ValueError):
    pass


class _NonFiniteError(ValueError):
    pass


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


def load_settings(settings_file: Path) -> dict[str, Any]:
    """`settings.json` document after validation; a missing file is `{}`."""
    original = _read(settings_file)
    if original is None:
        return {}
    return _parse(settings_file, original.data)


def installed_events(document: dict[str, Any], command: str) -> frozenset[str]:
    """Events that already have our hook object (any events, not just the six)."""
    hooks = document.get("hooks")
    if not isinstance(hooks, dict):
        return frozenset()
    return frozenset(
        event
        for event, groups in hooks.items()
        if isinstance(groups, list)
        and any(
            isinstance(group, dict)
            and isinstance(group.get("hooks"), list)
            and any(_is_ours(hook, command) for hook in group["hooks"])
            for group in groups
        )
    )


def install(
    settings_file: Path, script_file: Path, *, token_file: Path, url: str, now: datetime
) -> InstallResult:
    original = _read(settings_file)
    document = {} if original is None else _parse(settings_file, original.data)
    command = hook_command(script_file)
    present = installed_events(document, command)
    added = tuple(event for event in HOOK_EVENTS if event not in present)
    # Serialization before any write: an error does not leave even the script behind.
    data = _serialize(settings_file, _with_hooks(document, command, added)) if added else None
    script_changed = _save_script(script_file, hook_script(token_file, url))
    backup = None
    if data is not None:
        backup = _save_settings(settings_file, original, data, now)
    return InstallResult(
        settings_changed=data is not None,
        script_changed=script_changed,
        added_events=added,
        backup=backup,
    )


def uninstall(settings_file: Path, script_file: Path, *, now: datetime) -> UninstallResult:
    """Removes our entries. The script stays: §7.12 only talks about entries."""
    original = _read(settings_file)
    if original is None:
        return UninstallResult(settings_changed=False, removed=0, backup=None)
    document = _parse(settings_file, original.data)
    updated, removed = _without_hooks(document, hook_command(script_file))
    if removed == 0:
        return UninstallResult(settings_changed=False, removed=0, backup=None)
    backup = _save_settings(settings_file, original, _serialize(settings_file, updated), now)
    return UninstallResult(settings_changed=True, removed=removed, backup=backup)


# --- document ---


def _is_ours(hook: object, command: str) -> bool:
    return (
        isinstance(hook, dict) and hook.get("type") == "command" and hook.get("command") == command
    )


def _with_hooks(document: dict[str, Any], command: str, events: tuple[str, ...]) -> dict[str, Any]:
    updated = copy.deepcopy(document)
    hooks = updated.setdefault("hooks", {})
    for event in events:
        hooks.setdefault(event, []).append({"hooks": [{"type": "command", "command": command}]})
    return updated


def _without_hooks(document: dict[str, Any], command: str) -> tuple[dict[str, Any], int]:
    """Without our hook objects; only groups, lists and `hooks` emptied by this disappear."""
    if "hooks" not in document:
        return document, 0
    updated = copy.deepcopy(document)
    hooks: dict[str, Any] = updated["hooks"]
    removed = 0
    for event in list(hooks):
        kept_groups = []
        removed_here = 0
        for group in hooks[event]:
            kept = [hook for hook in group["hooks"] if not _is_ours(hook, command)]
            dropped = len(group["hooks"]) - len(kept)
            if dropped:
                removed_here += dropped
                if not kept:
                    continue
                group["hooks"] = kept
            kept_groups.append(group)
        if removed_here:
            removed += removed_here
            if kept_groups:
                hooks[event] = kept_groups
            else:
                del hooks[event]
    if removed and not hooks:
        del updated["hooks"]
    return updated, removed


def _unchanged(path: Path, description: str) -> HooksError:
    return HooksError(f"{path}: {description}; {UNCHANGED}")


def _os_reason(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


def _pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    # A repeated key would be lost on a rewrite, and `uninstall` would not restore the original.
    document = dict(pairs)
    if len(document) != len(pairs):
        raise _DuplicateKeyError
    return document


def _finite_float(text: str) -> float:
    # `1e400` gives inf, and `json.dumps` would write `Infinity`, which is JSON that Claude Code
    # will not load.
    value = float(text)
    if not math.isfinite(value):
        raise _NonFiniteError
    return value


def _reject_constant(_name: str) -> float:
    raise _NonFiniteError  # the literals `NaN`, `Infinity`, `-Infinity`


def _parse(path: Path, data: bytes) -> dict[str, Any]:
    # `from None` everywhere: JSONDecodeError holds the whole file in `.doc`, we do not tie it to
    # the error.
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _unchanged(path, "plik nie jest w UTF-8") from None
    try:
        document = json.loads(
            text,
            object_pairs_hook=_pairs_without_duplicates,
            parse_float=_finite_float,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        position = f"linia {exc.lineno}, kolumna {exc.colno}"
        raise _unchanged(path, f"niepoprawny JSON ({position})") from None
    except _DuplicateKeyError:
        raise _unchanged(path, "powtórzony klucz w obiekcie JSON") from None
    except _NonFiniteError:
        raise _unchanged(path, NON_FINITE) from None
    except (ValueError, RecursionError):
        raise _unchanged(path, "niepoprawny JSON") from None
    if not isinstance(document, dict):
        raise _unchanged(path, "oczekiwano obiektu JSON")
    _validate_hooks(path, document)
    return document


def _event_label(event: str) -> str:
    if event.isascii() and event.isidentifier() and len(event) <= MAX_EVENT_LABEL:
        return event
    return "<zdarzenie>"


def _validate_hooks(path: Path, document: dict[str, Any]) -> None:
    if "hooks" not in document:
        return
    hooks = document["hooks"]
    if not isinstance(hooks, dict):
        raise _unchanged(path, "hooks nie jest obiektem")
    for event, groups in hooks.items():
        where = f"hooks.{_event_label(event)}"
        if not isinstance(groups, list):
            raise _unchanged(path, f"{where} nie jest listą")
        for index, group in enumerate(groups):
            if not isinstance(group, dict):
                raise _unchanged(path, f"{where}[{index}] nie jest obiektem")
            if not isinstance(group.get("hooks"), list):
                raise _unchanged(path, f"{where}[{index}].hooks nie jest listą")


def _serialize(path: Path, document: dict[str, Any]) -> bytes:
    try:
        text = json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False)
        return (text + "\n").encode("utf-8")
    except UnicodeEncodeError:  # e.g. a lone surrogate from a `\ud800` sequence
        raise _unchanged(path, "dokumentu nie da się zapisać w UTF-8") from None
    except ValueError:  # second line of defense after `_parse`: we never write `NaN`/`Infinity`
        raise _unchanged(path, NON_FINITE) from None


# --- files ---


def _read(path: Path) -> _Original | None:
    """Bytes and mode of the file (through the symlink to the target); a missing file is None."""
    try:
        with path.open("rb") as handle:
            mode = stat.S_IMODE(os.fstat(handle.fileno()).st_mode)
            return _Original(handle.read(), mode)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _unchanged(path, f"nie można odczytać pliku ({_os_reason(exc)})") from None


def _write_temp(directory: Path, name: str, data: bytes, mode: int) -> Path:
    """Temporary file next to the target (same filesystem for `os.replace`) with mode `mode`."""
    fd, temp = tempfile.mkstemp(dir=directory, prefix=f".{name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return Path(temp)


def _save_script(script_file: Path, content: str) -> bool:
    data = content.encode("utf-8")
    try:
        with script_file.open("rb") as handle:
            mode = stat.S_IMODE(os.fstat(handle.fileno()).st_mode)
            if mode == SCRIPT_MODE and handle.read() == data:
                return False
    except OSError:
        pass  # missing or unreadable: the write below will say what is wrong
    try:
        script_file.parent.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
        temp = _write_temp(script_file.parent, script_file.name, data, SCRIPT_MODE)
    except OSError as exc:
        raise HooksError(f"{script_file}: nie można zapisać skryptu ({_os_reason(exc)})") from None
    try:
        os.replace(temp, script_file)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise HooksError(f"{script_file}: nie można zapisać skryptu ({_os_reason(exc)})") from None
    return True


def _backup(settings_file: Path, original: _Original, now: datetime) -> Path:
    """Copy `<settings>.bak-<time>` (on collision `-2`, `-3`, …) with the bytes and mode of the
    original.
    """
    base = f"{settings_file.name}.bak-{now.strftime(BACKUP_TIME_FORMAT)}"
    for attempt in itertools.count(1):
        candidate = settings_file.with_name(base if attempt == 1 else f"{base}-{attempt}")
        try:
            fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, original.mode)
        except FileExistsError:
            continue
        except OSError as exc:
            raise _unchanged(
                settings_file, f"nie można utworzyć kopii ({_os_reason(exc)})"
            ) from None
        try:
            with os.fdopen(fd, "wb") as handle:
                os.fchmod(handle.fileno(), original.mode)  # unaffected by umask
                handle.write(original.data)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            candidate.unlink(missing_ok=True)
            raise _unchanged(
                settings_file, f"nie można zapisać kopii ({_os_reason(exc)})"
            ) from None
        return candidate
    raise AssertionError("unreachable")  # pragma: no cover


def _current_bytes(target: Path, shown: Path) -> bytes | None:
    try:
        return target.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _unchanged(shown, f"nie można odczytać pliku ({_os_reason(exc)})") from None


def _save_settings(
    settings_file: Path, original: _Original | None, data: bytes, now: datetime
) -> Path | None:
    """Copy, then an atomic swap of the target (a symlink stays); returns the path of the copy."""
    target = Path(os.path.realpath(settings_file))
    if original is None:
        mode, backup = SETTINGS_MODE, None
        try:
            target.parent.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
        except OSError as exc:
            reason = f"nie można utworzyć katalogu ({_os_reason(exc)})"
            raise _unchanged(settings_file, reason) from None
    else:
        mode, backup = original.mode, _backup(settings_file, original, now)
    replaced = False
    try:
        try:
            temp = _write_temp(target.parent, target.name, data, mode)
        except OSError as exc:
            raise _unchanged(
                settings_file, f"nie można zapisać pliku ({_os_reason(exc)})"
            ) from None
        try:
            # Claude Code may have written the file after our read: then we do not overwrite its
            # change.
            expected = None if original is None else original.data
            if _current_bytes(target, settings_file) != expected:
                raise HooksError(
                    f"{settings_file} zmienił się w trakcie zapisu; {UNCHANGED},"
                    " uruchom polecenie ponownie"
                )
            try:
                os.replace(temp, target)
            except OSError as exc:
                reason = f"nie można zapisać pliku ({_os_reason(exc)})"
                raise _unchanged(settings_file, reason) from None
            replaced = True
        finally:
            if not replaced:
                temp.unlink(missing_ok=True)
    finally:
        if not replaced and backup is not None:
            backup.unlink(missing_ok=True)  # nothing changed, a backup would be misleading
    return backup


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
