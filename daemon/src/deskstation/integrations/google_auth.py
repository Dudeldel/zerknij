"""Zakresy OAuth Google i plik tokenu konta (spec §4.3, §7.7–§7.9).

Plik tokenu (`paths.google_token_file`) to jedna mapa JSON: klucze z
`google.oauth2.credentials.Credentials.to_json()`, przy czym `scopes` to przyznane zakresy,
oraz `email` i `sub` z tokenu ID. Niesie refresh token i `client_secret`, więc tryb 0600, a
treść pliku nigdy nie trafia do wyjątków.
"""

import json
import os
import secrets
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, TypeGuard

from deskstation.config import Config, GoogleAccountName

SCOPE_CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"
SCOPES_CHAT = (
    "https://www.googleapis.com/auth/chat.spaces.readonly",
    "https://www.googleapis.com/auth/chat.messages.readonly",
    "https://www.googleapis.com/auth/chat.users.readstate.readonly",
    "https://www.googleapis.com/auth/chat.memberships.readonly",
    "https://www.googleapis.com/auth/chat.users.spacesettings",
)
SCOPE_TASKS = "https://www.googleapis.com/auth/tasks"
# Pełny adres `userinfo.email` zamiast skrótu `email`: Google zwraca długą postać, a różnica
# daje w oauthlib błąd „Scope has changed”.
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
    """Problem z plikiem tokenu; komunikat jest stały, bez treści pliku."""

    def __init__(self, problem: TokenProblem, *, mode: int | None = None) -> None:
        message = _PROBLEM_MESSAGES[problem]
        if mode is not None:
            message = f"{message} ({mode:o}, wymagane 600)"
        super().__init__(message)
        self.problem: TokenProblem = problem
        self.mode = mode


def topics_using(config: Config, account: GoogleAccountName) -> list[str]:
    """Włączone tematy Google na tym koncie, w kolejności `calendar`, `chat`, `tasks`."""
    sections = {"calendar": config.calendar, "chat": config.chat, "tasks": config.tasks}
    return [
        name
        for name, section in sections.items()
        if section is not None and section.account == account
    ]


def required_scopes(config: Config, account: GoogleAccountName) -> tuple[str, ...]:
    """Zakresy tożsamości, potem zakresy tematów z `topics_using`, bez powtórzeń."""
    scopes = list(SCOPES_IDENTITY)
    for topic in topics_using(config, account):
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
    """Czyta plik tokenu, wymagając trybu bez bitów grupy i innych.

    `O_NONBLOCK`: FIFO pod ścieżką tokenu nie blokuje otwarcia, tylko kończy się „invalid”.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        raise GoogleTokenError("missing") from None
    except OSError:
        raise GoogleTokenError("invalid") from None
    try:
        with os.fdopen(fd, "rb") as handle:
            status = os.fstat(handle.fileno())
            mode = stat.S_IMODE(status.st_mode)
            if mode & 0o077:
                raise GoogleTokenError("mode", mode=mode)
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
    """Zapis atomowy: plik tymczasowy 0600 w tym samym katalogu, potem `os.replace`.

    Przy błędzie zostaje poprzedni plik, a plik tymczasowy jest usuwany.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = json.dumps(dict(info), indent=2, sort_keys=True).encode("utf-8")
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
