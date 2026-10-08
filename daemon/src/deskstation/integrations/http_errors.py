"""Klasyfikacja odpowiedzi i wyjątków HTTP na SourceFailure (spec §11).

Komunikat błędu trafia do tematu `health`, widocznego także przy blokadzie, więc zawiera tylko
usługę i kod HTTP, nazwę klasy wyjątku albo stały opis. Treść odpowiedzi i wyjątku idzie
wyłącznie do logu.
"""

from typing import Any

import httpx
import structlog

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind

log = structlog.get_logger(__name__)

# 4xx, po których RFC 9110/8470 pozwala powtórzyć to samo zapytanie: przejściowe, nie `config`.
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
    """`TimeoutError` pochodzi z łącznego limitu `asyncio.timeout` wokół zapytania."""
    log.warning("http_transport_error", service=service, error=f"{type(exc).__name__}: {exc}")
    if isinstance(exc, httpx.TimeoutException | TimeoutError):
        return SourceFailure(ErrorKind.NETWORK, f"{service}: przekroczono czas odpowiedzi")
    return SourceFailure(ErrorKind.NETWORK, f"{service}: błąd połączenia ({type(exc).__name__})")


def json_body(response: httpx.Response, service: str) -> Any:
    """Treść JSON; strona błędu pośrednika z kodem 200 to błąd sieci, a nie wyjątek."""
    try:
        return response.json()
    except ValueError as exc:  # JSONDecodeError i UnicodeDecodeError
        log.warning("http_bad_json", service=service, body=response.text[:500])
        raise SourceFailure(ErrorKind.NETWORK, f"{service}: odpowiedź nie jest JSON-em") from exc
