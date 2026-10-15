"""Classification of HTTP responses and exceptions into SourceFailure (spec §11).

The error message goes to the `health` topic, visible also while locked, so it contains only
the service and HTTP code, the exception class name or a constant description. Response and
exception content goes only to the log.
"""

from typing import Any

import httpx
import structlog

from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind

log = structlog.get_logger(__name__)

# 4xx after which RFC 9110/8470 allows repeating the same request: transient, not `config`.
RETRYABLE_4XX = frozenset({408, 421, 425})


def retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        return None


def check_response(response: httpx.Response, service: str) -> None:
    if response.is_success:
        return
    code = response.status_code
    log.warning("http_error", service=service, status=code, body=response.text[:500])
    if code in (401, 403):
        raise SourceFailure(ErrorKind.AUTH, f"{service}: HTTP {code}")
    if code == 429:
        raise SourceFailure(
            ErrorKind.RATE_LIMIT,
            f"{service}: HTTP 429 (limit zapytań)",
            retry_after_s=retry_after(response),
        )
    if code >= 500 or code in RETRYABLE_4XX:
        raise SourceFailure(ErrorKind.NETWORK, f"{service}: HTTP {code}")
    raise SourceFailure(ErrorKind.CONFIG, f"{service}: HTTP {code}")


def transport_failure(exc: httpx.RequestError | TimeoutError, service: str) -> SourceFailure:
    """`TimeoutError` comes from the total `asyncio.timeout` limit around the request."""
    log.warning("http_transport_error", service=service, error=f"{type(exc).__name__}: {exc}")
    if isinstance(exc, httpx.TimeoutException | TimeoutError):
        return SourceFailure(ErrorKind.NETWORK, f"{service}: przekroczono czas odpowiedzi")
    return SourceFailure(ErrorKind.NETWORK, f"{service}: błąd połączenia ({type(exc).__name__})")


def json_body(response: httpx.Response, service: str) -> Any:
    """JSON content; an intermediary's error page with code 200 is a network error, not an
    exception.
    """
    try:
        return response.json()
    except ValueError as exc:  # JSONDecodeError i UnicodeDecodeError
        log.warning("http_bad_json", service=service, body=response.text[:500])
        raise SourceFailure(ErrorKind.NETWORK, f"{service}: odpowiedź nie jest JSON-em") from exc
