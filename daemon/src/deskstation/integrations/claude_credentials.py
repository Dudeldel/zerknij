"""Poświadczenia Claude Code do limitów planu (spec §7.11).

Daemon przy każdym odczycie limitów czyta na nowo plik `~/.claude/.credentials.json`, bo Claude
Code sam odświeża i rotuje token. Plik jest otwierany wyłącznie do odczytu; daemon nigdy go nie
zapisuje i nigdy nie odświeża tokenu. Z dokumentu bierze tylko `claudeAiOauth.accessToken`
i `claudeAiOauth.expiresAt`.

Komunikaty `SourceFailure` trafiają do tematu `health`, widocznego także przy blokadzie, więc są
stałe. Błędy JSON i walidacji potrafią cytować wejście (token), dlatego parsowanie jest ręczne,
bez pydantic, a do logu trafia tylko nazwa klasy wyjątku.
"""

import json
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import structlog

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.logging_setup import masker

log = structlog.get_logger(__name__)

MISSING_MESSAGE = "Brak pliku poświadczeń Claude Code, zaloguj się w Claude Code"
UNREADABLE_MESSAGE = "Nieczytelny plik poświadczeń Claude Code"
EXPIRED_MESSAGE = "Token Claude Code wygasł, uruchom Claude Code"

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Token idzie do nagłówka HTTP. Znaki sterujące albo spoza ASCII dałyby błąd transportu, który
# cytuje nagłówek w postaci, której `masker` nie rozpozna, albo niesklasyfikowany wyjątek.
_TOKEN_RE = re.compile(r"[\x21-\x7e]+")


@dataclass(frozen=True)
class ClaudeCredentials:
    access_token: str = field(repr=False)
    expires_at: datetime | None


class _Unreadable(Exception):
    """Zły kształt dokumentu; treść celowo pusta, żeby nic z wejścia nie trafiło dalej."""


def _reject_constant(name: str) -> Any:
    """`NaN` i `Infinity` nie są JSON-em, a `json.loads` domyślnie je przyjmuje."""
    raise _Unreadable


def _expires_at(oauth: dict[str, Any]) -> datetime | None:
    if "expiresAt" not in oauth or oauth["expiresAt"] is None:
        return None
    value = oauth["expiresAt"]
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise _Unreadable
    try:
        return _EPOCH + timedelta(milliseconds=value)
    except OverflowError as exc:
        raise _Unreadable from exc


def _parse(raw: bytes) -> ClaudeCredentials:
    try:
        document = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except ValueError as exc:  # JSONDecodeError i UnicodeDecodeError
        raise _Unreadable from exc
    if not isinstance(document, dict):
        raise _Unreadable
    oauth = document.get("claudeAiOauth")
    if not isinstance(oauth, dict):
        raise _Unreadable
    token = oauth.get("accessToken")
    if not isinstance(token, str) or not _TOKEN_RE.fullmatch(token):
        raise _Unreadable
    return ClaudeCredentials(access_token=token, expires_at=_expires_at(oauth))


def read_credentials(path: Path) -> ClaudeCredentials:
    """Aktualny token z pliku poświadczeń; każdy udany odczyt dodaje token do maskowania logów."""
    try:
        with path.open("rb") as handle:
            raw = handle.read()
    except FileNotFoundError as exc:
        log.warning("claude_credentials_read_error", error=type(exc).__name__)
        raise SourceFailure(ErrorKind.AUTH, MISSING_MESSAGE) from None
    except OSError as exc:
        log.warning("claude_credentials_read_error", error=type(exc).__name__)
        raise SourceFailure(
            ErrorKind.AUTH,
            f"Nie można odczytać pliku poświadczeń Claude Code ({type(exc).__name__})",
        ) from None
    try:
        credentials = _parse(raw)
    except _Unreadable as exc:
        cause = exc.__cause__
        log.warning(
            "claude_credentials_unreadable",
            error=type(cause).__name__ if cause is not None else None,
        )
        # `from None`: wyjątek JSON (z fragmentem wejścia) nie wisi w łańcuchu błędu.
        raise SourceFailure(ErrorKind.AUTH, UNREADABLE_MESSAGE) from None
    masker.add(credentials.access_token)
    return credentials


def ensure_not_expired(credentials: ClaudeCredentials, now: datetime) -> None:
    """Wygasły token kończy odczyt bez zapytania HTTP; brak `expiresAt` oznacza ważny token."""
    if credentials.expires_at is not None and credentials.expires_at < now:
        raise SourceFailure(ErrorKind.AUTH, EXPIRED_MESSAGE)
