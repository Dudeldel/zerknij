"""Agent hook files (Claude Code's `settings.json`, Codex's `hooks.json`): adding and removing our
entries in `{"hooks": {Event: [{"hooks": [hook, …]}, …]}}`, and the hook script beside them.

The file is one the user works in and which the agent writes itself. Hence full validation first
(an error leaves the file untouched), a backup byte-identical to the original before writing, an
atomic write with a check that the file has not changed since it was read, and error messages
consisting only of the path and a fixed description: the file may hold secrets (e.g. `env`).

The caller decides which hook objects are its own (`IsOurs`) and what each event's entry holds
(`entries`), so one agent may use one command for every event and another a command per event.
"""

import copy
import itertools
import json
import math
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from zerknij.platform import private_files

FILE_MODE = 0o600
DIR_MODE = 0o700
SCRIPT_MODE = 0o700
BACKUP_TIME_FORMAT = "%Y%m%d-%H%M%S"
# The event name goes into the message only when it looks like a hook event name.
MAX_EVENT_LABEL = 64
UNCHANGED = "plik bez zmian"
NON_FINITE = "liczba spoza zakresu JSON (NaN albo nieskończoność)"

# (event, hook object) -> whether the object is our hook for that event.
IsOurs = Callable[[str, object], bool]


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
    script_removed: bool = False


@dataclass(frozen=True)
class _Original:
    data: bytes
    mode: int


class _DuplicateKeyError(ValueError):
    pass


class _NonFiniteError(ValueError):
    pass


def load_hooks(path: Path) -> dict[str, Any]:
    """The document after validation; a missing file is `{}`."""
    original = _read(path)
    if original is None:
        return {}
    return _parse(path, original.data)


def installed_events(document: dict[str, Any], is_ours: IsOurs) -> frozenset[str]:
    """Events that already have our hook object (any events, not just the ones we install)."""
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
            and any(is_ours(event, hook) for hook in group["hooks"])
            for group in groups
        )
    )


def install(
    path: Path,
    script: Path,
    *,
    script_content: str,
    entries: Mapping[str, Mapping[str, Any]],
    is_ours: IsOurs,
    now: datetime,
) -> InstallResult:
    """Adds a group `{"hooks": [entry]}` for each event of `entries` without our hook (in the
    order of `entries`) and writes the script.
    """
    original = _read(path)
    document = {} if original is None else _parse(path, original.data)
    present = installed_events(document, is_ours)
    added = tuple(event for event in entries if event not in present)
    # Serialization before any write: an error does not leave even the script behind.
    data = _serialize(path, _with_hooks(document, entries, added)) if added else None
    script_changed = _save_script(script, script_content)
    backup = None
    if data is not None:
        backup = _save_settings(path, original, data, now)
    return InstallResult(
        settings_changed=data is not None,
        script_changed=script_changed,
        added_events=added,
        backup=backup,
    )


def uninstall(
    path: Path, script: Path, *, is_ours: IsOurs, now: datetime, remove_script: bool = False
) -> UninstallResult:
    """Removes our entries; with `remove_script` then also the script (after the file is saved,
    so an error does not leave entries pointing at a missing script).
    """
    original = _read(path)
    backup = None
    removed = 0
    if original is not None:
        document = _parse(path, original.data)
        updated, removed = _without_hooks(document, is_ours)
        if removed:
            backup = _save_settings(path, original, _serialize(path, updated), now)
    script_removed = _remove_script(script) if remove_script else False
    return UninstallResult(
        settings_changed=removed > 0,
        removed=removed,
        backup=backup,
        script_removed=script_removed,
    )


def script_is_current(script: Path, content: str) -> bool:
    """The script has exactly `content` and `SCRIPT_MODE` (what `install` would leave now)."""
    try:
        with script.open("rb") as handle:
            current = private_files.has_mode(handle.fileno(), SCRIPT_MODE)
            return current and handle.read() == content.encode("utf-8")
    except OSError:
        return False


# --- document ---


def _with_hooks(
    document: dict[str, Any], entries: Mapping[str, Mapping[str, Any]], events: tuple[str, ...]
) -> dict[str, Any]:
    updated = copy.deepcopy(document)
    hooks = updated.setdefault("hooks", {})
    for event in events:
        entry = copy.deepcopy(dict(entries[event]))
        hooks.setdefault(event, []).append({"hooks": [entry]})
    return updated


def _without_hooks(document: dict[str, Any], is_ours: IsOurs) -> tuple[dict[str, Any], int]:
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
            kept = [hook for hook in group["hooks"] if not is_ours(event, hook)]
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
    # `1e400` gives inf, and `json.dumps` would write `Infinity`, which is JSON that the agent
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
            # Permission bits as they are. An owner-only file has no group and other bits on
            # Linux already; on Windows (where the bits are only the read-only flag) clearing them
            # makes `apply_mode` keep the copy and the rewrite owner-only too, while any other
            # file keeps the inherited ACL.
            mode = os.fstat(handle.fileno()).st_mode & 0o7777
            if private_files.is_private(handle.fileno()):
                mode &= ~0o077
            return _Original(handle.read(), mode)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _unchanged(path, f"nie można odczytać pliku ({_os_reason(exc)})") from None


def _write_temp(directory: Path, name: str, data: bytes, mode: int) -> Path:
    """Temporary file next to the target (same filesystem for `os.replace`) with mode `mode`
    (`private_files.apply_mode`).
    """
    fd, temp = tempfile.mkstemp(dir=directory, prefix=f".{name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            private_files.apply_mode(handle.fileno(), mode)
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
            current = private_files.has_mode(handle.fileno(), SCRIPT_MODE)
            if current and handle.read() == data:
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


def _remove_script(script_file: Path) -> bool:
    """Removes the script; False when it did not exist."""
    try:
        script_file.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise HooksError(f"{script_file}: nie można usunąć skryptu ({_os_reason(exc)})") from None
    return True


def _backup(settings_file: Path, original: _Original, now: datetime) -> Path:
    """Copy `<file>.bak-<time>` (on collision `-2`, `-3`, …) with the bytes and mode of the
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
                # unaffected by umask
                private_files.apply_mode(handle.fileno(), original.mode)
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
        mode, backup = FILE_MODE, None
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
            # The agent may have written the file after our read: then we do not overwrite its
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
