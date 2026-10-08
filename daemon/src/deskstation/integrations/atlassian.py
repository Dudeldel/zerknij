"""Wspólne zapytania do Jiry i Bitbucketa (spec §7.4, §7.5, §11).

Jedno miejsce na Basic auth, limity czasu i klasyfikację błędów. Komunikaty błędów trafiają do
tematu `health` (widocznego także przy blokadzie), więc powstają tylko ze stałych: nazwy usługi,
kodu HTTP i nazwy klasy wyjątku. Treść odpowiedzi idzie wyłącznie do logu.
"""

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations.http_client import TIMEOUT, TOTAL_TIMEOUT_S
from deskstation.integrations.http_errors import check_response, json_body, transport_failure

log = structlog.get_logger(__name__)


class ResourceNotFound(SourceFailure):
    """404: zasób z configu nie istnieje (np. repo w `bitbucket.repos`), więc błąd `config`."""

    def __init__(self, service: str) -> None:
        super().__init__(ErrorKind.CONFIG, f"{service}: HTTP 404")


async def request_json(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    service: str,
    auth: httpx.Auth,
    auth_hint: str,
    params: Mapping[str, str | int] | Sequence[tuple[str, str | int]] | None = None,
    json: Any = None,
) -> Any:
    """Zapytanie z Basic auth; zwraca treść JSON (dla 204 `None`) albo rzuca `SourceFailure`.

    Bez podążania za przekierowaniami: `Authorization` nie może trafić pod obcy adres.
    `auth_hint` (jak naprawić uwierzytelnianie) dochodzi do komunikatu błędu `auth`.
    """
    # Lista par zachowuje kolejność i powtórzone klucze; httpx koduje `+` jako `%2B`.
    pairs: list[tuple[str, str | int | float | bool | None]] | None = None
    if params is not None:
        pairs = list(params.items() if isinstance(params, Mapping) else params)
    try:
        async with asyncio.timeout(TOTAL_TIMEOUT_S):
            response = await http.request(
                method,
                url,
                params=pairs,
                json=json,
                headers={"Accept": "application/json"},
                auth=auth,
                timeout=TIMEOUT,
                follow_redirects=False,
            )
    except (httpx.RequestError, TimeoutError) as exc:
        raise transport_failure(exc, service) from exc
    if response.status_code == 404:
        log.warning("http_error", service=service, status=404, body=response.text[:500])
        raise ResourceNotFound(service)
    try:
        check_response(response, service)
    except SourceFailure as failure:
        if failure.kind == ErrorKind.AUTH:
            raise SourceFailure(ErrorKind.AUTH, f"{failure.message}, {auth_hint}") from failure
        raise
    if response.status_code == 204:
        return None
    return json_body(response, service)


def next_page_url(value: object, *, prefix: str, service: str) -> str | None:
    """Adres następnej strony z odpowiedzi; tylko pod `prefix`, inaczej `internal`.

    Pole `next` pochodzi z odpowiedzi serwera. Obcy adres dostałby nagłówek `Authorization`.
    W logu tylko typ i host: wartość może nieść treść albo token w zapytaniu.
    """
    if value is None or value == "":
        return None
    if isinstance(value, str) and value.startswith(prefix):
        return value
    host: str | None = None
    if isinstance(value, str):
        try:
            host = urlsplit(value).hostname
        except ValueError:
            host = None
    log.warning("next_page_url_rejected", service=service, type=type(value).__name__, host=host)
    raise SourceFailure(ErrorKind.INTERNAL, f"{service}: nieoczekiwany adres następnej strony")


def shape_failure(exc: Exception, *, service: str, event: str) -> SourceFailure:
    """`internal` dla odpowiedzi o nieoczekiwanym kształcie; w komunikacie tylko klasa wyjątku.

    Do logu (`event`) trafia klasa wyjątku i (dla KeyError) nazwa brakującego pola: treść wyjątku
    mogłaby nieść fragment ticketu albo PR-a, a komunikat idzie do `health` (widocznego przy
    blokadzie).
    """
    field = exc.args[0] if isinstance(exc, KeyError) and exc.args else None
    log.warning(event, error=type(exc).__name__, field=field)
    return SourceFailure(
        ErrorKind.INTERNAL, f"{service}: nieoczekiwany kształt odpowiedzi ({type(exc).__name__})"
    )
