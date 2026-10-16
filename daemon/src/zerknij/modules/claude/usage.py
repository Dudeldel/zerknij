"""`claude_usage` topic (spec §7.11): Claude plan limits and statistics from `ccusage`.

Mapping of the `GET /api/oauth/usage` response, confirmed by a recording (2026-10-02, Team plan):

| Topic field                                   | Response field                                 |
|-----------------------------------------------|------------------------------------------------|
| `session_5h.used_pct`, `session_5h.resets_at` | `five_hour.utilization`, `five_hour.resets_at` |
| `weekly.used_pct`, `weekly.resets_at`         | `seven_day.utilization`, `seven_day.resets_at` |

- `utilization` is a percentage 0-100 (`11.0` = "11% used" on claude.ai), with no scale
  conversion;
- `resets_at` is ISO 8601 with microseconds and an offset (`+00:00`), converted to
  Europe/Warsaw;
- `weekly` is "All models" on claude.ai/settings/usage.

The other response fields (`seven_day_opus`, `seven_day_sonnet`, `extra_usage`, `limits[]`,
`spend` and others) are neither mapped nor validated (decision 2026-10-02). The `limits[]` list
carries the same percentages, but the source of truth is `five_hour` and `seven_day`.

The message for an unrecognized shape is constant, and the `claude_usage_parse_error` log has
only the key path from the mapping and the type name, never values from the response.

The limits client (the endpoint used by `/usage` in Claude Code) receives just the token and
returns raw JSON; mapping to the topic is done by the source. Its error messages consist only of
the service name, the HTTP code or the exception class name (`http_errors`).

Credentials: on every limits read the daemon re-reads Claude Code's `.credentials.json`, because
Claude Code itself refreshes and rotates the token. The file is opened read-only; the daemon
never writes it and never refreshes the token. From the document it takes only
`claudeAiOauth.accessToken` and `claudeAiOauth.expiresAt`. `SourceFailure` messages go to the
`health` topic, visible also while locked, so they are constant. JSON and validation errors can
quote the input (the token), which is why parsing is manual, without pydantic, and only the
exception class name goes to the log.
"""

import asyncio
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import structlog
from pydantic import BaseModel

from zerknij.core.clock import TZ, Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.http import TIMEOUT, TOTAL_TIMEOUT_S
from zerknij.core.http_errors import check_response, json_body, transport_failure
from zerknij.core.supervisor import PollingSource
from zerknij.core.topics import ErrorKind
from zerknij.modules.claude.ccusage import CcusageClient, ClaudeStats
from zerknij.modules.claude.config import ClaudeConfig

log = structlog.get_logger(__name__)

# --- Limits client (the endpoint used by `/usage` in Claude Code) ---

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
ANTHROPIC_BETA = "oauth-2025-04-20"
SERVICE = "Anthropic"


class AnthropicUsageClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def fetch(self, access_token: str) -> Any:
        headers = {"Authorization": f"Bearer {access_token}", "anthropic-beta": ANTHROPIC_BETA}
        try:
            async with asyncio.timeout(TOTAL_TIMEOUT_S):
                response = await self._http.get(USAGE_URL, headers=headers, timeout=TIMEOUT)
        except (httpx.RequestError, TimeoutError) as exc:
            raise transport_failure(exc, SERVICE) from exc
        check_response(response, SERVICE)
        return json_body(response, SERVICE)


# --- Claude Code credentials ---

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


def _parse_credentials(raw: bytes) -> ClaudeCredentials:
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


def read_credentials(path: Path, *, mask: Callable[[str], None]) -> ClaudeCredentials:
    """Current token from the credentials file; every successful read passes the token to `mask`
    (the log masker)."""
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
        credentials = _parse_credentials(raw)
    except _Unreadable as exc:
        cause = exc.__cause__
        log.warning(
            "claude_credentials_unreadable",
            error=type(cause).__name__ if cause is not None else None,
        )
        # `from None`: the JSON exception (with an input fragment) does not linger in the error
        # chain.
        raise SourceFailure(ErrorKind.AUTH, UNREADABLE_MESSAGE) from None
    mask(credentials.access_token)
    return credentials


def ensure_not_expired(credentials: ClaudeCredentials, now: datetime) -> None:
    """An expired token ends the read without an HTTP request; a missing `expiresAt` means a valid
    token.
    """
    if credentials.expires_at is not None and credentials.expires_at < now:
        raise SourceFailure(ErrorKind.AUTH, EXPIRED_MESSAGE)


# --- The `claude_usage` topic ---

UNRECOGNIZED_MESSAGE = "Anthropic: nierozpoznany kształt odpowiedzi limitów"

# Topic field -> top-level key of the response.
_WINDOWS = {"session_5h": "five_hour", "weekly": "seven_day"}


class UsageWindow(BaseModel):
    used_pct: float | None
    resets_at: datetime | None


class ClaudeUsageData(BaseModel):
    session_5h: UsageWindow | None
    weekly: UsageWindow | None
    stats: ClaudeStats | None


class _Unrecognized(Exception):
    def __init__(self, path: str, value: Any) -> None:
        super().__init__(path)
        self.path = path
        self.type_name = type(value).__name__


def _percent(value: Any, path: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise _Unrecognized(path, value)
    return float(value)


def _reset_time(value: Any, path: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _Unrecognized(path, value)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise _Unrecognized(path, value) from None
    if moment.utcoffset() is None:
        raise _Unrecognized(path, value)
    return moment.astimezone(TZ)


def _window(raw: dict[str, Any], key: str) -> UsageWindow | None:
    window = raw.get(key)
    if window is None:
        return None
    if not isinstance(window, dict):
        raise _Unrecognized(key, window)
    return UsageWindow(
        used_pct=_percent(window.get("utilization"), f"{key}.utilization"),
        resets_at=_reset_time(window.get("resets_at"), f"{key}.resets_at"),
    )


def _parse(raw: Any) -> ClaudeUsageData:
    if not isinstance(raw, dict):
        raise _Unrecognized("$", raw)
    if not any(key in raw for key in _WINDOWS.values()):
        raise _Unrecognized("$", raw)
    return ClaudeUsageData(
        session_5h=_window(raw, _WINDOWS["session_5h"]),
        weekly=_window(raw, _WINDOWS["weekly"]),
        stats=None,
    )


def parse_usage(raw: Any) -> ClaudeUsageData:
    """Limits from the response; a missing key or `null` gives `null`, a bad type is
    `SourceFailure`.
    """
    try:
        return _parse(raw)
    except _Unrecognized as exc:
        log.warning("claude_usage_parse_error", path=exc.path, type=exc.type_name)
        raise SourceFailure(ErrorKind.INTERNAL, UNRECOGNIZED_MESSAGE) from None


class ClaudeUsageSource(PollingSource):
    """Limits every `usage_interval_s`, and in the same read, concurrently, ccusage statistics.

    Statistics are due on the first attempt and then every `stats_interval_s` after the previous
    attempt (successful or not). Their error does not break the topic: the last successful ones
    stay, or `null`.
    """

    topic = "claude_usage"

    def __init__(
        self,
        client: AnthropicUsageClient,
        config: ClaudeConfig,
        clock: Clock,
        *,
        stats: CcusageClient,
        mask: Callable[[str], None],
    ) -> None:
        self._client = client
        self._mask = mask
        self._config = config
        self._clock = clock
        self._ccusage = stats
        self._stats: ClaudeStats | None = None
        self._stats_attempted_at: float | None = None

    async def poll(self) -> ClaudeUsageData:
        # gather without TaskGroup: a limits error must not cancel ccusage, and cancelling `poll`
        # (stop, 30 s limit) cancels both.
        limits, _ = await asyncio.gather(
            self._limits(), self._refresh_stats(), return_exceptions=True
        )
        if isinstance(limits, BaseException):
            raise limits
        return limits.model_copy(update={"stats": self._stats})

    def interval(self) -> float:
        return self._config.usage_interval_s

    async def _limits(self) -> ClaudeUsageData:
        credentials = read_credentials(self._config.credentials_file, mask=self._mask)
        ensure_not_expired(credentials, self._clock.now())
        raw = await self._client.fetch(credentials.access_token)
        return parse_usage(raw)

    def _stats_due(self) -> bool:
        last = self._stats_attempted_at
        return last is None or self._clock.monotonic() - last >= self._config.stats_interval_s

    async def _refresh_stats(self) -> None:
        if not self._stats_due():
            return
        self._stats_attempted_at = self._clock.monotonic()
        try:
            self._stats = await self._ccusage.stats(self._clock.now().date())
        except SourceFailure as exc:
            log.warning("claude_stats_failed", kind=str(exc.kind), error=exc.message)
        except Exception as exc:
            log.warning("claude_stats_failed", error=type(exc).__name__)
