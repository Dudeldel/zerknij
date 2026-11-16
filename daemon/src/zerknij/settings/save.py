"""Saving the panel's config and secret changes to `config.yaml` and `secrets.yaml` (plan S11).

One save, under one lock (concurrent saves run one after another):

1. Refuse a symlinked file (`core.error.symlink`, as the v1 rewrite does): replacing it would
   either turn the link into a plain file or write outside the config directory.
2. Read both files again and compare their revision with the one the panel loaded
   (`Conflict` on a hand edit in between, plan note 19).
3. Apply the secret changes to the secrets file (a `set` with an empty value means "unchanged"),
   validate the config and the secrets as the daemon does at start (`missing_secrets` too), and
   dump both, checking that the dump reads back as the same data.
4. A file whose content would not change (the same bytes, or the same data in other bytes, e.g.
   with comments) is left alone; with neither changed nothing is written (`Saved(False)`). The
   config is compared in the JSON form `GET /config` gave the panel (dates and keys as text), and
   a whole float equals the same int (the browser's JSON writes `21.0` as `21`); `true` is not `1`.
5. First the temporary files are written (`config.yaml` with its current mode, `secrets.yaml`
   0600; created 0600 and given the mode before any byte), with one more holding the current
   config when both files are replaced. Then each file to replace is copied to `<name>.bak-panel`
   (its current bytes, 0600, through a temporary file and `os.replace`, so an existing backup is
   overwritten and a link at that name is replaced, never followed): a failure before this step
   leaves the previous backups. Then the temporary files are renamed over the files, config first.
   When the secrets rename fails, the staged config is renamed back (no new write right after a
   failed one). A secrets file is created only when it gets content.

The panel's save drops comments (YAML stays the source of truth, spec decision 4). No error,
log line or exception text holds a file's content or a secret value.
"""

import copy
import os
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import structlog
import yaml

from zerknij.config import Config, config_version_error, known_sections, validate_config_raw
from zerknij.config_files import dump_yaml, sync_dir, write_temp
from zerknij.config_migration import CONFIG_VERSION, migrate_secrets_1_to_2
from zerknij.core.model import FieldError
from zerknij.core.sections import SectionSpec
from zerknij.secrets import missing_secrets, validate_secrets_raw
from zerknij.settings.files import (
    CONFIG_UNREADABLE,
    SECRETS_UNREADABLE,
    SettingsFileError,
    jsonable,
    parse_file,
    read_file,
    revision,
)

__all__ = [
    "BACKUP_SUFFIX",
    "CONFIG_CHANGED_MESSAGE",
    "SECRETS_MODE",
    "SYMLINK",
    "WRITE_FAILED_MESSAGE",
    "Conflict",
    "Rejected",
    "SaveFailed",
    "Saved",
    "SecretChange",
    "SettingsWriter",
    "apply_secret_changes",
    "same_data",
    "v2_secrets",
    "validate_files",
]

log = structlog.get_logger()

BACKUP_SUFFIX = ".bak-panel"
SECRETS_MODE = 0o600
# A config file the save creates (none before) gets the secrets' mode: never wider than needed.
NEW_CONFIG_MODE = 0o600
SYMLINK = "core.error.symlink"
# Constant texts of the API's error bodies: nothing of the request or the files in them.
WRITE_FAILED_MESSAGE = "Nie udało się zapisać ustawień"
CONFIG_CHANGED_MESSAGE = "Pliki konfiguracji zmieniły się od wczytania panelu; wczytaj go ponownie"


@dataclass(frozen=True)
class SecretChange:
    """One change of a `secrets.yaml` field: `set` it to `value`, or `remove` it."""

    section: str
    path: tuple[str, ...]
    op: Literal["set", "remove"]
    value: str | None = None

    def __repr__(self) -> str:  # the value stays out of any log or traceback
        return f"SecretChange({self.section!r}, {self.path!r}, {self.op!r})"


def apply_secret_changes(
    raw_secrets: Mapping[str, Any], changes: Sequence[SecretChange]
) -> dict[str, Any]:
    """A copy of the raw (v2) secrets with `changes` applied in order.

    `set` creates the mappings on the way (replacing anything else there); `remove` deletes the
    field and the mappings it leaves empty, the section included.
    """
    result = copy.deepcopy(dict(raw_secrets))
    for change in changes:
        keys = (change.section, *change.path)
        if change.op == "set":
            node: dict[str, Any] = result
            for key in keys[:-1]:
                child = node.get(key)
                if not isinstance(child, dict):
                    child = node[key] = {}
                node = child
            node[keys[-1]] = change.value
            continue
        chain: list[dict[str, Any]] = [result]
        for key in keys[:-1]:
            child = chain[-1].get(key)
            if not isinstance(child, dict):
                break
            chain.append(child)
        else:
            chain[-1].pop(keys[-1], None)
            for depth in range(len(chain) - 1, 0, -1):
                if chain[depth]:
                    break
                del chain[depth - 1][keys[depth - 1]]
    return result


def v2_secrets(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The raw secrets in the v2 layout (a v1 file migrated in memory, as validation does)."""
    if raw.get("version", 1) == 1:
        return migrate_secrets_1_to_2(raw)
    return dict(raw)


def validate_files(
    raw_config: Mapping[str, Any],
    raw_secrets: Mapping[str, Any],
    *,
    sections: Sequence[SectionSpec[Any, Any]],
) -> list[FieldError]:
    """Every error of the config and the secrets, as the daemon checks them at start; the secrets'
    errors (missing required ones included) go under `secrets`."""
    return _validate(raw_config, raw_secrets, sections=sections)[1]


def _validate(
    raw_config: Mapping[str, Any],
    raw_secrets: Mapping[str, Any],
    *,
    sections: Sequence[SectionSpec[Any, Any]],
) -> tuple[Config | None, list[FieldError]]:
    """`validate_files` with the validated config (None when there are errors)."""
    config, errors = validate_config_raw(raw_config, sections=sections)
    secrets_specs = [spec for spec in sections if spec.secrets_model is not None]
    secrets, secrets_errors = validate_secrets_raw(raw_secrets, specs=secrets_specs)
    errors += [_prefixed(error) for error in secrets_errors]
    if config is not None and secrets is not None:
        missing = missing_secrets(config, secrets, specs=secrets_specs)
        errors += [_prefixed(error) for error in missing]
    return (None, errors) if errors else (config, errors)


def _prefixed(error: FieldError) -> FieldError:
    return FieldError(("secrets", *error.path), error.code, error.params, error.message)


@dataclass(frozen=True)
class Saved:
    """The save went through; `changed` is False when nothing had to be written.

    With `changed`, `config` is the validated config that was written (not compared: results are
    compared by what was written) and `secrets_changed` says whether `secrets.yaml` was replaced.
    """

    changed: bool
    config: Config | None = field(default=None, compare=False)
    secrets_changed: bool = False


@dataclass(frozen=True)
class Rejected:
    """Validation errors; nothing was written."""

    errors: list[FieldError]


@dataclass(frozen=True)
class Conflict:
    """The files changed since the panel loaded them; nothing was written."""


class SaveFailed(Exception):
    """A write step failed; the text names the step, the file and the OS reason only."""

    def __init__(self, step: str, path: Path, reason: str) -> None:
        super().__init__(f"{step} {path}: {reason}")
        self.step = step
        self.path = path
        self.reason = reason


@dataclass(frozen=True)
class _Replace:
    """One file to replace: its new bytes and mode, and its current bytes (None: no file)."""

    path: Path
    data: bytes
    mode: int
    original: bytes | None
    original_mode: int

    @property
    def backup(self) -> Path:
        return self.path.with_name(self.path.name + BACKUP_SUFFIX)


class SettingsWriter:
    """Saves the panel's config and secret changes (module docstring); one save at a time."""

    def __init__(
        self,
        config_path: Path,
        secrets_path: Path,
        *,
        sections: Sequence[SectionSpec[Any, Any]] | None = None,
    ) -> None:
        self._config_path = config_path
        self._secrets_path = secrets_path
        self._sections = tuple(known_sections() if sections is None else sections)
        # A thread lock: the save runs in a worker thread, and a cancelled request must not let
        # the next save start while this one is still writing.
        self._lock = threading.Lock()

    def save(
        self,
        raw_config: Mapping[str, Any],
        secret_changes: Sequence[SecretChange],
        expected_revision: str,
    ) -> Saved | Rejected | Conflict:
        """Validate and write (module docstring). Errors: `SettingsFileError` (a file cannot be
        read or is a symlink), `SaveFailed` (a write step failed; the files are as before, except
        when putting the config back failed too, which is logged)."""
        with self._lock:
            return self._save(raw_config, secret_changes, expected_revision)

    def _save(
        self,
        raw_config: Mapping[str, Any],
        secret_changes: Sequence[SecretChange],
        expected_revision: str,
    ) -> Saved | Rejected | Conflict:
        config_path, secrets_path = self._config_path, self._secrets_path
        for path in (config_path, secrets_path):
            if path.is_symlink():
                raise SettingsFileError(SYMLINK, {"path": str(path)})
        config_bytes = read_file(config_path, CONFIG_UNREADABLE)
        secrets_bytes = read_file(secrets_path, SECRETS_UNREADABLE)
        if revision(config_bytes, secrets_bytes) != expected_revision:
            return Conflict()
        current_config = parse_file(config_bytes, config_path, CONFIG_UNREADABLE)
        current_secrets = parse_file(secrets_bytes, secrets_path, SECRETS_UNREADABLE)

        version = raw_config.get("version", CONFIG_VERSION)
        if type(version) is int and version == 1:
            # Valid in memory (v1 is migrated) but never written: the panel writes version 2.
            return Rejected([config_version_error(version)])
        config_out = _version_first(raw_config, version)
        changes = [c for c in secret_changes if c.op == "remove" or c.value]
        secrets_v2 = apply_secret_changes(v2_secrets(current_secrets), changes)
        secrets_out = _version_first(secrets_v2, secrets_v2.get("version", CONFIG_VERSION))
        config, errors = _validate(config_out, secrets_out, sections=self._sections)
        if config is None:
            return Rejected(errors)

        config_data = _dump(config_path, config_out)
        has_secrets = any(key != "version" for key in secrets_out)
        secrets_data = (
            _dump(secrets_path, secrets_out) if secrets_bytes is not None or has_secrets else None
        )
        replaces: list[_Replace] = []
        # Compared as the panel got it from `GET /config` (`jsonable`): a date or a non-text
        # key there that comes back as text is no change.
        if not _unchanged(config_bytes, jsonable(current_config), config_data, config_out):
            mode = _mode(config_path) if config_bytes is not None else NEW_CONFIG_MODE
            replaces.append(_Replace(config_path, config_data, mode, config_bytes, mode))
        if secrets_data is not None and not _unchanged(
            secrets_bytes, current_secrets, secrets_data, secrets_out
        ):
            original_mode = _mode(secrets_path) if secrets_bytes is not None else SECRETS_MODE
            replaces.append(
                _Replace(secrets_path, secrets_data, SECRETS_MODE, secrets_bytes, original_mode)
            )
        if not replaces:
            return Saved(changed=False)
        _write(replaces)
        log.info(
            "settings_saved",
            files=[replace.path.name for replace in replaces],
        )
        return Saved(
            changed=True,
            config=config,
            secrets_changed=any(replace.path == secrets_path for replace in replaces),
        )


def _version_first(raw: Mapping[str, Any], version: Any) -> dict[str, Any]:
    return {"version": version, **{key: value for key, value in raw.items() if key != "version"}}


def _mode(path: Path) -> int:
    try:
        # Permission bits as they are (Windows: only the read-only bit, which `apply_mode` ignores).
        return os.lstat(path).st_mode & 0o7777
    except OSError as exc:
        raise SaveFailed("stat", path, _reason(exc)) from None


def _dump(path: Path, data: dict[str, Any]) -> bytes:
    """`data` as YAML that reads back as exactly `data` (the same types too)."""
    try:
        dumped = dump_yaml(data)
        same = _same(yaml.safe_load(dumped.decode("utf-8")), data)
    except (yaml.YAMLError, UnicodeError, ValueError):
        # Without the exception text: it may quote a secret.
        raise SaveFailed("dump", path, "invalid data") from None
    if not same:
        raise SaveFailed("dump", path, "data does not read back")
    return dumped


def _same(left: Any, right: Any, *, numbers: bool = False) -> bool:
    """Deep equality that also compares types (`1 == True == 1.0` in Python, not in a file).

    With `numbers`, an int and a float (never a bool) are equal when their values are.
    """
    if type(left) is not type(right):
        return numbers and _number(left) and _number(right) and bool(left == right)
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _same(left[k], right[k], numbers=numbers) for k in left
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _same(a, b, numbers=numbers) for a, b in zip(left, right, strict=True)
        )
    return bool(left == right)


def same_data(left: Any, right: Any) -> bool:
    """Whether two JSON values are the same data, a whole float equal to the same int (the
    browser's JSON writes `21.0` as `21`); `true` is not `1`."""
    return _same(left, right, numbers=True)


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _unchanged(
    current_bytes: bytes | None, current: dict[str, Any], data: bytes, new: dict[str, Any]
) -> bool:
    """Whether writing `new` would change nothing: the same bytes, or the same data with an int
    for a whole float (the browser's JSON round trip turns `21.0` into `21`)."""
    if current_bytes is None:
        return False
    return current_bytes == data or _same(current, new, numbers=True)


def _write(replaces: Sequence[_Replace]) -> None:
    directories = {replace.path.parent for replace in replaces}
    temps: list[Path] = []
    try:
        for replace in replaces:
            temps.append(_temp(replace.path, replace.data, replace.mode, step="temp"))
        targets = list(temps)
        # What a failed later rename puts back, staged now: the rollback is then a rename only.
        restores: dict[Path, Path] = {}
        for replace in replaces[:-1]:
            if replace.original is not None:
                restore = _temp(replace.path, replace.original, replace.original_mode, step="temp")
                temps.append(restore)
                restores[replace.path] = restore
        # The backups only now: a failure before this point leaves the previous ones.
        for replace in replaces:
            if replace.original is not None:
                _write_file(replace.backup, replace.original, SECRETS_MODE, step="backup")
        for directory in directories:
            sync_dir(directory)
        done: list[_Replace] = []
        for replace, temp in zip(replaces, targets, strict=True):
            try:
                os.replace(temp, replace.path)
            except OSError as exc:
                _restore(done, restores)
                for directory in directories:
                    sync_dir(directory)
                raise SaveFailed("replace", replace.path, _reason(exc)) from None
            done.append(replace)
    finally:
        for temp in temps:
            _remove_quietly(temp)  # after a rename it no longer exists
    for directory in directories:
        sync_dir(directory)


def _temp(path: Path, data: bytes, mode: int, *, step: str) -> Path:
    try:
        return write_temp(path.parent, path.name, data, mode)
    except OSError as exc:
        raise SaveFailed(step, path, _reason(exc)) from None


def _write_file(path: Path, data: bytes, mode: int, *, step: str) -> None:
    """`data` at `path` through a temporary file and a rename (an entry there is replaced)."""
    temp = _temp(path, data, mode, step=step)
    try:
        os.replace(temp, path)
    except OSError as exc:
        _remove_quietly(temp)
        raise SaveFailed(step, path, _reason(exc)) from None


def _restore(done: Sequence[_Replace], restores: Mapping[Path, Path]) -> None:
    """Put back the files already replaced, from their staged copies (`restores`; the backups
    hold the same bytes)."""
    for replace in reversed(done):
        try:
            if replace.original is None:
                replace.path.unlink(missing_ok=True)
            else:
                os.replace(restores[replace.path], replace.path)
        except OSError as exc:
            log.error(
                "settings_restore_failed",
                path=str(replace.path),
                backup=str(replace.backup),
                reason=_reason(exc),
            )


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _reason(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__
