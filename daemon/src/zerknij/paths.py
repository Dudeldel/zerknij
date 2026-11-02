"""Daemon file paths under the platform base directories, overridable with environment variables
in tests."""

import functools
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from zerknij.platform import hook_script
from zerknij.platform import paths as platform_paths


def config_dir() -> Path:
    override = os.environ.get("ZERKNIJ_CONFIG_DIR")
    if override:
        return Path(override)
    return platform_paths.config_home() / "zerknij"


def state_dir() -> Path:
    override = os.environ.get("ZERKNIJ_STATE_DIR")
    if override:
        return Path(override)
    return platform_paths.state_home() / "zerknij"


def config_file() -> Path:
    return config_dir() / "config.yaml"


def api_token_file() -> Path:
    return config_dir() / "api_token"


def secrets_file() -> Path:
    return config_dir() / "secrets.yaml"


def state_db_file() -> Path:
    return state_dir() / "state.db"


def google_dir() -> Path:
    return config_dir() / "google"


def google_client_file(account: str) -> Path:
    return google_dir() / f"client-{account}.json"


def google_token_file(account: str) -> Path:
    return google_dir() / f"token-{account}.json"


def claude_dir() -> Path:
    """Claude Code configuration directory: `$CLAUDE_CONFIG_DIR` or `~/.claude`."""
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    if override:
        return Path(override)
    return Path.home() / ".claude"


def claude_settings_file() -> Path:
    return claude_dir() / "settings.json"


def claude_hook_script() -> Path:
    return config_dir() / hook_script.script_name("claude-hook")


def codex_home() -> Path:
    """Codex's data directory: `$CODEX_HOME` or `~/.codex`."""
    override = os.environ.get("CODEX_HOME")
    if override:
        return Path(override)
    return Path.home() / ".codex"


def codex_hook_script() -> Path:
    return config_dir() / hook_script.script_name("codex-hook")


def log_file() -> Path | None:
    """The daemon's log file; `None` where stdout goes to a journal (Linux)."""
    if platform_paths.uses_journal():
        return None
    return state_dir() / "logs" / "zerknij.log"


BUNDLE_FILE = "bundle.json"

_NOT_READABLE = "nieczytelny"
_INVALID_JSON = "niepoprawny JSON"
_OUTSIDE_ROOT = "plik firmware poza katalogiem instalacji"


@dataclass(frozen=True)
class BundleFirmware:
    file: Path  # absolute, inside the installation
    version: str


@dataclass(frozen=True)
class Bundle:
    """An installed bundle: `root` holds `runtime/` (the interpreter and the daemon), `share/`
    (web display, extensions, firmware) and `bundle.json`."""

    root: Path
    version: str
    commit: str
    firmware: BundleFirmware | None

    @property
    def python(self) -> Path:
        return self.root / "runtime" / "python.exe"

    @property
    def share(self) -> Path:
        return self.root / "share"


class BundleError(Exception):
    """`bundle.json` is unreadable or invalid: a broken installation."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class _FirmwareFile(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    file: str
    # As `usblink.link.safe_firmware` accepts it: printable ASCII, at most 32 characters.
    version: Annotated[str, StringConstraints(pattern=r"^[\x20-\x7e]{1,32}$")]


class _BundleFile(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    version: Annotated[str, StringConstraints(min_length=1)]
    commit: Annotated[str, StringConstraints(pattern=r"^[0-9a-fA-F]{7,40}$")]
    firmware: _FirmwareFile | None = None


def bundle(prefix: Path | None = None) -> Bundle | None:
    """The installed bundle that the interpreter at `prefix` (default `sys.prefix`) belongs to:
    `bundle.json` lies next to the runtime directory. `None` in a checkout, where there is none.
    Raises `BundleError` when it is broken."""
    return _read_bundle(prefix if prefix is not None else Path(sys.prefix))


@functools.cache
def _read_bundle(prefix: Path) -> Bundle | None:
    root = prefix.parent.absolute()
    path = root / BUNDLE_FILE
    if not path.is_file():
        return None

    def broken(reason: str) -> BundleError:
        return BundleError(f"Uszkodzony plik {path}: {reason}")

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise broken(_NOT_READABLE) from None
    try:
        data = json.loads(text)
    except ValueError:
        raise broken(_INVALID_JSON) from None
    try:
        parsed = _BundleFile.model_validate(data)
    except ValidationError as exc:
        error = exc.errors()[0]
        name = ".".join(str(part) for part in error["loc"])
        if not name:  # the top level is not an object
            raise broken(_INVALID_JSON) from None
        kind = "brak pola" if error["type"] == "missing" else "niepoprawne pole"
        raise broken(f"{kind} {name}") from None
    firmware = None
    if parsed.firmware is not None:
        file = parsed.firmware.file
        if _escapes(root, file):
            raise broken(_OUTSIDE_ROOT)
        firmware_path = root / file
        if not firmware_path.is_file():
            raise broken(f"brak pliku firmware {file}")
        firmware = BundleFirmware(firmware_path, parsed.firmware.version)
    return Bundle(root, parsed.version, parsed.commit, firmware)


def _escapes(root: Path, file: str) -> bool:
    """Whether a relative POSIX `file` is absolute or leaves `root` (`..`, a link)."""
    posix, windows = PurePosixPath(file), PureWindowsPath(file)
    if posix.is_absolute() or windows.is_absolute() or windows.drive or windows.root:
        return True
    if ".." in posix.parts or ".." in windows.parts:
        return True
    return not (root / file).resolve().is_relative_to(root.resolve())


def extensions_dir() -> Path:
    """The Chrome extension to load and the Thunderbird add-on to pack: `share/extensions` of the
    installed bundle, otherwise `daemon/extensions` of the checkout the package runs from (an
    editable install, as the service runs it)."""
    installed = bundle()
    if installed is not None:
        return installed.share / "extensions"
    return Path(__file__).resolve().parents[2] / "extensions"
