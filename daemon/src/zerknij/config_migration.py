"""Migration of the config and secrets from layout v1 to v2: raw (plain dict) and on disk."""

import copy
import os
import stat
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import Any

import yaml

from zerknij.config import ConfigError, config_from_raw, parse_config_text
from zerknij.platform import private_files
from zerknij.secrets import (
    SecretsError,
    parse_secrets_text,
    secrets_from_raw,
)

CONFIG_VERSION = 2

# v1 top-level key -> (v2 section, key inside it); v1 `google` is merged into `google` as is.
_MOVES: dict[str, tuple[str, str]] = {
    "jira": ("atlassian", "jira"),
    "bitbucket": ("atlassian", "bitbucket"),
    "dev_repo": ("atlassian", "dev_repo"),
    "branch": ("atlassian", "branch"),
    "calendar": ("google", "calendar"),
    "chat": ("google", "chat"),
    "tasks": ("google", "tasks"),
    "macros": ("macros", "items"),
    "macro_board": ("macros", "board"),
    "standup": ("macros", "standup"),
}
_CORE_KEYS = ("api", "privacy", "logging", "ui", "display_usb")


def config_version(raw: Mapping[str, Any]) -> int:
    """Layout version of a raw config or secrets mapping (1 when `version` is missing)."""
    if "version" not in raw:
        return 1
    version = raw["version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise ConfigError(f"version musi być liczbą całkowitą, jest {version!r}")
    return version


def migrate_config_1_to_2(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Move v1 keys to their v2 sections; unknown keys stay for validation to report."""
    raw = copy.deepcopy(dict(raw))  # the result never shares nested values with the input
    result: dict[str, Any] = {"version": 2}
    for key in _CORE_KEYS:
        if key in raw:
            result[key] = raw[key]
    for key, value in raw.items():
        if key == "version" or key in _CORE_KEYS:
            continue
        if value is None and (key == "google" or key in _MOVES):
            continue  # a null v1 section (e.g. its lines commented out) is an absent one
        if key == "google":
            # v1 `google` holds `accounts`; a non-mapping is left for validation to report.
            content = dict(value) if isinstance(value, Mapping) else {"accounts": value}
            result.setdefault("google", {}).update(content)
        elif key in _MOVES:
            section, name = _MOVES[key]
            result.setdefault(section, {})[name] = value
        elif isinstance(result.get(key), dict) and isinstance(value, Mapping):
            # An unknown key colliding with a v2 section: merge, so nothing is lost silently.
            result[key] = {**value, **result[key]}
        else:
            result[key] = value
    return result


def migrate_secrets_1_to_2(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Move v1 secrets (`jira`, `bitbucket`) under `atlassian`."""
    raw = copy.deepcopy(dict(raw))
    result: dict[str, Any] = {"version": 2}
    atlassian: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "version":
            continue
        if key in ("jira", "bitbucket"):
            if value is not None:  # a null v1 entry is an absent one
                atlassian[key] = value
        else:
            result[key] = value
    if atlassian:
        existing = result.get("atlassian")
        if isinstance(existing, Mapping):
            # An `atlassian` key next to v1 keys: merge, so no credential is lost silently.
            result["atlassian"] = {**existing, **atlassian}
        elif existing is None:
            result["atlassian"] = atlassian
        # Otherwise the existing non-mapping stays for validation to report.
    return result


# --- files ---

SECRETS_MODE = 0o600
_BACKUP_SUFFIX = ".bak-v1"


@dataclass(frozen=True)
class _Rewrite:
    """A validated v2 replacement for a v1 file, not written yet."""

    path: Path
    original: bytes
    data: bytes
    mode: int  # of the new file
    backup_mode: int
    error: type[ConfigError] | type[SecretsError]
    report: Callable[[Path], str]


def migrate_files(config_path: Path, secrets_path: Path) -> list[str]:
    """Rewrite v1 config and secrets files to v2; returns report lines. Error: ConfigError or
    SecretsError (secrets errors never contain the file content).

    Both files are read, migrated and validated before anything is written, so an invalid file
    leaves both untouched. Each rewrite first copies the original bytes to a new backup
    (`<name>.bak-v1`, then `.bak-v1.2`, ...; never overwritten), then replaces the file atomically.
    Files other than v1 (v2, unknown version, missing) are left for the loaders. A symlinked v1
    file is refused: rewriting would either replace the link with a plain file or write outside
    the config directory.
    """
    rewrites = [
        rewrite
        for rewrite in (_config_rewrite(config_path), _secrets_rewrite(secrets_path))
        if rewrite is not None
    ]
    done: list[str] = []
    for rewrite in rewrites:
        try:
            done.append(_apply(rewrite))
        except (ConfigError, SecretsError) as exc:
            if not done:
                raise
            # The config is already rewritten: say so together with the secrets error.
            raise rewrite.error("\n".join([*done, str(exc)])) from None
    return done


def _config_rewrite(path: Path) -> _Rewrite | None:
    loaded = _load_raw(path, parse_config_text)
    if loaded is None:
        return None
    original, raw = loaded
    try:
        if config_version(raw) != 1:
            return None
    except ConfigError:
        return None  # a bad version is load_config's to report
    migrated = migrate_config_1_to_2(raw)
    data = _dump(path, migrated, ConfigError)
    # What will be on disk must load: validate the dumped text, not the in-memory dict.
    config_from_raw(_read_back(path, data, migrated, ConfigError), source=str(path))
    _refuse_symlink(path, ConfigError)
    # Permission bits as they are (on Windows only the read-only bit, which `apply_mode` ignores).
    mode = path.stat().st_mode & 0o7777
    return _Rewrite(
        path,
        original,
        data,
        mode,
        mode,
        ConfigError,
        lambda backup: (
            f"Konfiguracja przepisana do wersji 2: {path} "
            f"(kopia: {backup}; komentarze zostały tylko w kopii)"
        ),
    )


def _secrets_rewrite(path: Path) -> _Rewrite | None:
    try:
        private = private_files.is_private(path)
    except OSError:
        return None
    if not private:
        # load_secrets reports it; a rewrite must not quietly fix the mode of exposed tokens.
        return None
    loaded = _load_raw(path, parse_secrets_text)
    if loaded is None:
        return None
    original, raw = loaded
    version = raw.get("version", 1)
    if type(version) is not int or version != 1:
        return None  # v2, or a bad version for load_secrets to report
    migrated = migrate_secrets_1_to_2(raw)
    data = _dump(path, migrated, SecretsError)
    secrets_from_raw(_read_back(path, data, migrated, SecretsError), source=str(path))
    _refuse_symlink(path, SecretsError)
    return _Rewrite(
        path,
        original,
        data,
        SECRETS_MODE,
        SECRETS_MODE,
        SecretsError,
        lambda backup: f"Sekrety przepisane do wersji 2: {path} (kopia: {backup})",
    )


def _load_raw(
    path: Path, parse: Callable[[Path, str], dict[str, Any]]
) -> tuple[bytes, dict[str, Any]] | None:
    """The file's bytes (through a symlink) and raw mapping; None when missing or unreadable.

    A file that cannot be read or parsed is left for the loader, which reports it in its own words.
    """
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            return None
        original = path.read_bytes()
        return original, parse(path, original.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ConfigError, SecretsError):
        return None


class _Dumper(yaml.SafeDumper):
    """Safe YAML with readable Unicode, except for the line breaks that do not survive in plain
    or single-quoted scalars (NEL, LS, PS) and BOM: strings with them are double-quoted, escaped.
    """


_ESCAPED = frozenset("\x85\u2028\u2029\ufeff")


def _represent_str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = '"' if _ESCAPED.intersection(value) else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _represent_str)


def _dump(path: Path, data: dict[str, Any], error: type[ConfigError] | type[SecretsError]) -> bytes:
    try:
        text = yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True)
        return text.encode("utf-8")
    except (yaml.YAMLError, UnicodeEncodeError):
        # Without the exception text: it may quote secrets.
        raise error(_dump_failed(path)) from None


def _read_back(
    path: Path,
    data: bytes,
    migrated: dict[str, Any],
    error: type[ConfigError] | type[SecretsError],
) -> dict[str, Any]:
    """The dumped text parsed again; it must give exactly the migrated data."""
    try:
        parsed = yaml.safe_load(data.decode("utf-8"))
    except (yaml.YAMLError, ValueError):
        raise error(_dump_failed(path)) from None
    if parsed != migrated:
        raise error(_dump_failed(path))
    return dict(parsed)


def _dump_failed(path: Path) -> str:
    return f"{path}: nie można zapisać treści w wersji 2; plik nie został zmieniony"


def _refuse_symlink(path: Path, error: type[ConfigError] | type[SecretsError]) -> None:
    if path.is_symlink():
        raise error(
            f"{path} jest dowiązaniem symbolicznym, więc nie zostanie przepisany do wersji 2; "
            "zastąp go zwykłym plikiem albo przepisz plik docelowy ręcznie (docs/setup.md)"
        )


def _apply(rewrite: _Rewrite) -> str:
    path = rewrite.path
    backup = _write_backup(rewrite)
    try:
        temp = _write_new(path.parent, path.name, rewrite.data, rewrite.mode)
        try:
            os.replace(temp, path)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    except OSError as exc:
        _remove_quietly(backup)  # the original is untouched, so its copy is not needed
        raise rewrite.error(
            f"{path}: nie można zapisać pliku w wersji 2 ({_reason(exc)}); "
            "plik nie został zmieniony"
        ) from None
    _sync_dir(path.parent)
    return rewrite.report(backup)


def _write_backup(rewrite: _Rewrite) -> Path:
    """Original bytes to the first free `<name>.bak-v1[.N]`; an existing entry is never touched."""
    path = rewrite.path
    for number in count(1):
        suffix = _BACKUP_SUFFIX if number == 1 else f"{_BACKUP_SUFFIX}.{number}"
        backup = path.with_name(path.name + suffix)
        try:
            # O_EXCL: an existing file or symlink (even a dangling one) is never followed.
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, SECRETS_MODE)
        except FileExistsError:
            continue
        except OSError as exc:
            raise rewrite.error(_backup_failed(path, backup, exc)) from None
        try:
            with os.fdopen(fd, "wb") as handle:
                private_files.apply_mode(handle.fileno(), rewrite.backup_mode)
                handle.write(rewrite.original)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            _remove_quietly(backup)
            raise rewrite.error(_backup_failed(path, backup, exc)) from None
        _sync_dir(path.parent)
        return backup
    raise AssertionError("unreachable")


def _backup_failed(path: Path, backup: Path, exc: OSError) -> str:
    return f"{path}: nie można zapisać kopii {backup} ({_reason(exc)}); plik nie został zmieniony"


def _write_new(directory: Path, name: str, data: bytes, mode: int) -> Path:
    """Temporary file next to the target (same filesystem for `os.replace`), synced to disk."""
    fd, temp = tempfile.mkstemp(dir=directory, prefix=f".{name}.", suffix=".tmp")  # mode 0600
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


def _sync_dir(directory: Path) -> None:
    """Make a new or renamed entry durable; best effort, the file operation itself succeeded."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _reason(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__
