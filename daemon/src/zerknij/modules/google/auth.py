"""Google OAuth scopes, the account token file and the OAuth client file (spec §4.3, §7.7-§7.9).

The token file (`paths.google_token_file`) is a single JSON map: keys from
`google.oauth2.credentials.Credentials.to_json()`, where `scopes` are the granted scopes,
plus `email` and `sub` from the ID token. It carries the refresh token and `client_secret`, so
it is owner-only (mode 0600, an owner-only ACL on Windows), and the file content never reaches
exceptions.
"""

import json
import os
import secrets
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeGuard

from zerknij.modules.google.config import GoogleAccountName, GoogleSection
from zerknij.platform import private_files

SCOPE_CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"
SCOPES_CHAT = (
    "https://www.googleapis.com/auth/chat.spaces.readonly",
    "https://www.googleapis.com/auth/chat.messages.readonly",
    "https://www.googleapis.com/auth/chat.users.readstate.readonly",
    "https://www.googleapis.com/auth/chat.memberships.readonly",
    "https://www.googleapis.com/auth/chat.users.spacesettings",
)
SCOPE_TASKS = "https://www.googleapis.com/auth/tasks"
# The full `userinfo.email` URL instead of the short `email`: Google returns the long form, and
# the difference causes a "Scope has changed" error in oauthlib.
SCOPES_IDENTITY = ("openid", "https://www.googleapis.com/auth/userinfo.email")

TOPIC_SCOPES: dict[str, tuple[str, ...]] = {
    "calendar": (SCOPE_CALENDAR,),
    "chat": SCOPES_CHAT,
    "tasks": (SCOPE_TASKS,),
}

REQUIRED_TOKEN_KEYS = ("refresh_token", "client_id", "client_secret", "token_uri", "email", "sub")

TokenProblem = Literal["missing", "mode", "invalid"]

_PROBLEM_MESSAGES: dict[TokenProblem, str] = {
    "missing": "brak pliku tokenu",
    "mode": "plik tokenu ma za szerokie uprawnienia",
    "invalid": "plik tokenu jest nieczytelny albo niekompletny",
}


class GoogleTokenError(Exception):
    """A problem with the token file; the message is constant, without the file content.

    `mode` is the file's permissions as `private_files.describe` gives them (octal on Linux).
    """

    def __init__(self, problem: TokenProblem, *, mode: str | None = None) -> None:
        message = _PROBLEM_MESSAGES[problem]
        if mode is not None:
            message = f"{message} ({mode}, wymagane {private_files.required()})"
        super().__init__(message)
        self.problem: TokenProblem = problem
        self.mode = mode


def topics_using(google: GoogleSection | None, account: GoogleAccountName) -> list[str]:
    """Enabled Google topics on this account, in the order `calendar`, `chat`, `tasks`."""
    if google is None:
        return []
    sections = {"calendar": google.calendar, "chat": google.chat, "tasks": google.tasks}
    return [
        name
        for name, section in sections.items()
        if section is not None and section.account == account
    ]


def required_scopes(google: GoogleSection | None, account: GoogleAccountName) -> tuple[str, ...]:
    """Identity scopes, then the scopes of the topics from `topics_using`, without repeats."""
    scopes = list(SCOPES_IDENTITY)
    for topic in topics_using(google, account):
        scopes.extend(scope for scope in TOPIC_SCOPES[topic] if scope not in scopes)
    return tuple(scopes)


def _valid_token_info(info: object) -> TypeGuard[dict[str, Any]]:
    if not isinstance(info, dict):
        return False
    if not all(isinstance(info.get(key), str) and info[key] for key in REQUIRED_TOKEN_KEYS):
        return False
    scopes = info.get("scopes")
    return isinstance(scopes, list) and all(isinstance(scope, str) for scope in scopes)


def read_token_file(path: Path) -> dict[str, Any]:
    """Reads the token file, requiring an owner-only file (a mode without group and other bits,
    an owner-only ACL on Windows).

    `O_NONBLOCK`: a FIFO under the token path does not block the open, it just ends as "invalid".
    """
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        raise GoogleTokenError("missing") from None
    except OSError:
        raise GoogleTokenError("invalid") from None
    try:
        with os.fdopen(fd, "rb") as handle:
            status = os.fstat(handle.fileno())
            if not private_files.is_private(handle.fileno()):
                raise GoogleTokenError("mode", mode=private_files.describe(handle.fileno()))
            if not stat.S_ISREG(status.st_mode):
                raise GoogleTokenError("invalid")
            raw = handle.read()
    except OSError:
        raise GoogleTokenError("invalid") from None
    try:
        info = json.loads(raw.decode("utf-8"))
    except ValueError:  # JSONDecodeError i UnicodeDecodeError
        raise GoogleTokenError("invalid") from None
    if not _valid_token_info(info):
        raise GoogleTokenError("invalid")
    return info


def write_token_file(path: Path, info: Mapping[str, Any]) -> None:
    """Atomic write: an owner-only temporary file in the same directory, then `os.replace`.

    On error the previous file stays, and the temporary file is removed.
    """
    _write_private(path, json.dumps(dict(info), indent=2, sort_keys=True).encode("utf-8"))


def write_client_file(path: Path, data: bytes) -> None:
    """The OAuth client file (it holds the client secret), written as the token file is: 0600,
    atomically."""
    _write_private(path, data)


ClientProblem = Literal["invalid", "web"]


class ClientJsonError(Exception):
    """A client JSON the wizard cannot use: not JSON or incomplete (`invalid`), or a "Web
    application" client (`web`). The message is constant, without the file content."""

    def __init__(self, problem: ClientProblem) -> None:
        super().__init__(f"client JSON: {problem}")
        self.problem: ClientProblem = problem


@dataclass(frozen=True)
class ClientInfo:
    """What a Desktop app client JSON names (its secret stays in the file)."""

    client_id: str


_CLIENT_KEYS = ("client_id", "client_secret", "auth_uri", "token_uri")


_LOOPBACK = ("http://localhost", "http://127.0.0.1")


def parse_client_json(text: str) -> ClientInfo:
    """The client JSON downloaded from the Google Cloud console for a "Desktop app" client
    (`{"installed": {...}}` with `client_id`, `client_secret`, `auth_uri`, `token_uri` and a
    loopback address in `redirect_uris`). ClientJsonError otherwise."""
    try:
        data = json.loads(text)
    except ValueError:
        raise ClientJsonError("invalid") from None
    if not isinstance(data, dict):
        raise ClientJsonError("invalid")
    installed = data.get("installed")
    if not isinstance(installed, dict):
        raise ClientJsonError("web" if isinstance(data.get("web"), dict) else "invalid")
    if not all(isinstance(installed.get(key), str) and installed[key] for key in _CLIENT_KEYS):
        raise ClientJsonError("invalid")
    redirects = installed.get("redirect_uris")
    if not isinstance(redirects, list) or not any(
        isinstance(uri, str) and uri.startswith(_LOOPBACK) for uri in redirects
    ):
        raise ClientJsonError("invalid")
    return ClientInfo(client_id=installed["client_id"])


def client_file_ready(path: Path) -> bool:
    """Whether the account's client file is a regular file with mode 600 (an owner-only ACL on
    Windows), as `auth google` and the wizard's consent require."""
    try:
        status = path.stat()
        return stat.S_ISREG(status.st_mode) and private_files.has_mode(path, 0o600)
    except OSError:
        return False


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0), 0o600
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            private_files.restrict(temporary)  # before the token is written
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
