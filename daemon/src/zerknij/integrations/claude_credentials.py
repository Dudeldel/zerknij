"""Claude Code credentials for plan limits (spec §7.11).

On every limits read the daemon re-reads the `~/.claude/.credentials.json` file, because
Claude Code itself refreshes and rotates the token. The file is opened read-only; the daemon
never writes it and never refreshes the token. From the document it takes only
`claudeAiOauth.accessToken` and `claudeAiOauth.expiresAt`.

`SourceFailure` messages go to the `health` topic, visible also while locked, so they are
constant. JSON and validation errors can quote the input (the token), which is why parsing is
manual, without pydantic, and only the exception class name goes to the log.
"""

import json
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import structlog

from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.logging_setup import masker

log = structlog.get_logger(__name__)

MISSING_MESSAGE = "Brak pliku poświadczeń Claude Code, zaloguj się w Claude Code"
UNREADABLE_MESSAGE = "Nieczytelny plik poświadczeń Claude Code"
EXPIRED_MESSAGE = "Token Claude Code wygasł, uruchom Claude Code"

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# The token goes into an HTTP header. Control or non-ASCII characters would cause a transport
# error that quotes the header in a form `masker` does not recognize, or an unclassified
# exception.
_TOKEN_RE = re.compile(r"[\x21-\x7e]+")


@dataclass(frozen=True)
class ClaudeCredentials:
    access_token: str = field(repr=False)
    expires_at: datetime | None


class _Unreadable(Exception):
    """Bad document shape; the text is intentionally empty so that nothing from the input goes
    further.
    """


def _reject_constant(name: str) -> Any:
    """`NaN` and `Infinity` are not JSON, yet `json.loads` accepts them by default."""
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
    """Current token from the credentials file; every successful read adds the token to log
    masking."""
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
        # `from None`: the JSON exception (with an input fragment) does not linger in the error
        # chain.
        raise SourceFailure(ErrorKind.AUTH, UNREADABLE_MESSAGE) from None
    masker.add(credentials.access_token)
    return credentials


def ensure_not_expired(credentials: ClaudeCredentials, now: datetime) -> None:
    """An expired token ends the read without an HTTP request; a missing `expiresAt` means a valid
    token.
    """
    if credentials.expires_at is not None and credentials.expires_at < now:
        raise SourceFailure(ErrorKind.AUTH, EXPIRED_MESSAGE)
