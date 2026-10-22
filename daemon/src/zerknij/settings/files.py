"""Reading `config.yaml` and `secrets.yaml` as they are for the settings panel, with a revision.

The panel edits the raw files (YAML stays the source of truth), so they are read on every request.
The revision covers both files' bytes, so a save can tell a hand edit made while the panel was
open (plan, note 19). A missing file reads as an empty mapping and has its own revision part.

Errors never carry file content: a YAML error's text quotes the line (in `secrets.yaml` possibly
a token), so a `SettingsFileError` names only the file.
"""

import datetime
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

__all__ = [
    "CONFIG_UNREADABLE",
    "SECRETS_UNREADABLE",
    "RawFiles",
    "SettingsFileError",
    "jsonable",
    "parse_file",
    "read_file",
    "read_raw_files",
    "read_raw_secrets",
    "revision",
]

CONFIG_UNREADABLE = "core.error.config_unreadable"
SECRETS_UNREADABLE = "core.error.secrets_unreadable"


class SettingsFileError(Exception):
    """A file the panel cannot read or parse; `code` and `params` as for the catalog."""

    def __init__(self, code: str, params: Mapping[str, str | int]) -> None:
        super().__init__(code)
        self.code = code
        self.params = dict(params)

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code, "params": dict(self.params)}


@dataclass(frozen=True)
class RawFiles:
    config: dict[str, Any]
    secrets: dict[str, Any] = field(repr=False)
    revision: str


def _part(data: bytes | None) -> bytes:
    if data is None:
        return b"\x00"
    return b"\x01" + len(data).to_bytes(8, "big") + data


def revision(config_bytes: bytes | None, secrets_bytes: bytes | None) -> str:
    """SHA-256 over both files, each length-prefixed (`None`: the file does not exist)."""
    return hashlib.sha256(_part(config_bytes) + _part(secrets_bytes)).hexdigest()


def read_file(path: Path, code: str) -> bytes | None:
    """The file's bytes (`None` when it does not exist); `SettingsFileError` with `code`."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        raise SettingsFileError(code, {"path": str(path)}) from None


def parse_file(data: bytes | None, path: Path, code: str) -> dict[str, Any]:
    """The top-level mapping of a file's bytes (`{}` for none); `SettingsFileError` with `code`."""
    if data is None:
        return {}
    try:
        raw = yaml.safe_load(data.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError, ValueError):
        # `ValueError`: PyYAML's constructor on a value like a bad date; its text quotes it.
        raise SettingsFileError(code, {"path": str(path)}) from None
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise SettingsFileError(code, {"path": str(path)})
    return raw


def jsonable(value: Any) -> Any:
    """A YAML value as JSON (as `GET /config` gives it): dates as ISO text, keys and other
    non-JSON values as their `str`."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, list | tuple):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, datetime.date):
        return value.isoformat()
    return str(value)


def read_raw_files(config_path: Path, secrets_path: Path) -> RawFiles:
    """Both files' top-level mappings as parsed and their revision; `SettingsFileError`."""
    config_bytes = read_file(config_path, CONFIG_UNREADABLE)
    secrets_bytes = read_file(secrets_path, SECRETS_UNREADABLE)
    return RawFiles(
        config=parse_file(config_bytes, config_path, CONFIG_UNREADABLE),
        secrets=parse_file(secrets_bytes, secrets_path, SECRETS_UNREADABLE),
        revision=revision(config_bytes, secrets_bytes),
    )


def read_raw_secrets(secrets_path: Path) -> dict[str, Any]:
    """The secrets file's top-level mapping alone (no revision); `SettingsFileError`."""
    return parse_file(read_file(secrets_path, SECRETS_UNREADABLE), secrets_path, SECRETS_UNREADABLE)
