"""Shared Jira and Bitbucket requests (spec §7.4, §7.5, §11).

One place for Basic auth, timeouts and error classification. Error messages go to the `health`
topic (visible also while locked), so they are built only from constants: the service name,
the HTTP code and the exception class name. Response content goes only to the log.
"""

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog

from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.integrations.http_client import TIMEOUT, TOTAL_TIMEOUT_S
from zerknij.integrations.http_errors import check_response, json_body, transport_failure

log = structlog.get_logger(__name__)


class ResourceNotFound(SourceFailure):
    """404: a config resource does not exist (e.g. a repo in `bitbucket.repos`), so a `config`
    error.
    """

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
    """A request with Basic auth; returns the JSON content (`None` for 204) or raises
    `SourceFailure`.

    No following of redirects: `Authorization` must not reach a foreign address.
    `auth_hint` (how to fix authentication) is added to the `auth` error message.
    """
    # A list of pairs preserves order and repeated keys; httpx encodes `+` as `%2B`.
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
    """URL of the next page from the response; only under `prefix`, otherwise `internal`.

    The `next` field comes from the server response. A foreign URL would receive the
    `Authorization` header. Only the type and host go to the log: the value may carry content or a
    token in the query.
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
    """`internal` for a response of unexpected shape; the message has only the exception class.

    The log (`event`) gets the exception class and (for KeyError) the missing field name: the
    exception text could carry a fragment of a ticket or PR, and the message goes to `health`
    (visible while locked).
    """
    field = exc.args[0] if isinstance(exc, KeyError) and exc.args else None
    log.warning(event, error=type(exc).__name__, field=field)
    return SourceFailure(
        ErrorKind.INTERNAL, f"{service}: nieoczekiwany kształt odpowiedzi ({type(exc).__name__})"
    )
