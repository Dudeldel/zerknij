"""Requests to Google APIs with the account token and Google error classification (spec §11).

Error reasons from the response body are only compared against constant sets. Only the
service, the HTTP code, the account name and a constant description go into the message.
"""

import asyncio
from collections.abc import Collection, Mapping
from typing import Any

import httpx
import structlog

from zerknij.config import GoogleAccountName
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.integrations.google_account import GoogleAccount
from zerknij.integrations.http_client import TIMEOUT, TOTAL_TIMEOUT_S
from zerknij.integrations.http_errors import (
    check_response,
    json_body,
    retry_after,
    transport_failure,
)

log = structlog.get_logger(__name__)

ERROR_INFO_TYPE = "type.googleapis.com/google.rpc.ErrorInfo"
# Calendar and Tasks report rate limits as 403, not 429.
RATE_LIMIT_REASONS = frozenset(
    {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "RATE_LIMIT_EXCEEDED"}
)
API_DISABLED_REASONS = frozenset({"accessNotConfigured", "SERVICE_DISABLED"})


def _list_of_maps(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def error_reasons(response: httpx.Response) -> frozenset[str]:
    """`error.errors[].reason` and `reason` from `ErrorInfo` in `error.details[]`; other content:
    empty.
    """
    try:
        body = response.json()
    except ValueError:
        return frozenset()
    error = body.get("error") if isinstance(body, Mapping) else None
    if not isinstance(error, Mapping):
        return frozenset()
    reasons = [item.get("reason") for item in _list_of_maps(error.get("errors"))]
    reasons += [
        item.get("reason")
        for item in _list_of_maps(error.get("details"))
        if item.get("@type") == ERROR_INFO_TYPE
    ]
    return frozenset(reason for reason in reasons if isinstance(reason, str))


def check_google_response(
    response: httpx.Response, service: str, account: GoogleAccountName
) -> None:
    if response.is_success:
        return
    code = response.status_code
    if code not in (401, 403):
        check_response(response, service)
        return
    log.warning(
        "http_error", service=service, account=account, status=code, body=response.text[:500]
    )
    fix = f"uruchom zerknij auth google --account {account}"
    if code == 401:
        raise SourceFailure(ErrorKind.AUTH, f"{service}: HTTP 401 ({fix})")
    reasons = error_reasons(response)
    if reasons & RATE_LIMIT_REASONS:
        raise SourceFailure(
            ErrorKind.RATE_LIMIT,
            f"{service}: HTTP 403 (limit zapytań)",
            retry_after_s=retry_after(response),
        )
    if reasons & API_DISABLED_REASONS:
        raise SourceFailure(
            ErrorKind.AUTH,
            f"{service}: HTTP 403 (API wyłączone w projekcie Google Cloud, zob. docs/setup.md)",
        )
    raise SourceFailure(ErrorKind.AUTH, f"{service}: HTTP 403 (brak uprawnień, {fix})")


async def _attempt(
    http: httpx.AsyncClient,
    account: GoogleAccount,
    method: str,
    url: str,
    service: str,
    scopes: Collection[str],
    params: Mapping[str, str | int] | None,
    json: Mapping[str, Any] | None,
) -> httpx.Response:
    token = await account.access_token(scopes)
    try:
        async with asyncio.timeout(TOTAL_TIMEOUT_S):
            return await http.request(
                method,
                url,
                params=params,
                json=json,
                headers={"Authorization": f"Bearer {token}"},
                timeout=TIMEOUT,
            )
    except (httpx.RequestError, TimeoutError) as exc:
        raise transport_failure(exc, service) from exc


async def google_request(
    http: httpx.AsyncClient,
    account: GoogleAccount,
    method: str,
    url: str,
    *,
    service: str,
    scopes: Collection[str],
    params: Mapping[str, str | int] | None = None,
    json: Mapping[str, Any] | None = None,
) -> httpx.Response:
    """Response not yet checked; after a 401 one retry with a refreshed token."""
    response = await _attempt(http, account, method, url, service, scopes, params, json)
    if response.status_code != 401:
        return response
    log.info("google_token_rejected", service=service, account=account.name)
    account.invalidate()
    return await _attempt(http, account, method, url, service, scopes, params, json)


async def google_json(
    http: httpx.AsyncClient,
    account: GoogleAccount,
    url: str,
    *,
    service: str,
    scopes: Collection[str],
    params: Mapping[str, str | int] | None = None,
) -> Any:
    """GET, response check and JSON content."""
    response = await google_request(
        http, account, "GET", url, service=service, scopes=scopes, params=params
    )
    check_google_response(response, service, account.name)
    return json_body(response, service)
