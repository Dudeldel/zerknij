"""Wspólne zapytania Atlassian: Basic auth, klasyfikacja błędów, adres następnej strony."""

import asyncio
import base64
import json

import httpx
import pytest
import respx

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations import atlassian
from deskstation.integrations.atlassian import ResourceNotFound, next_page_url, request_json

URL = "https://demo.atlassian.net/rest/api/3/status"
BITBUCKET_PREFIX = "https://api.bitbucket.org/2.0/"
AUTH = httpx.BasicAuth("ktos@example.invalid", "test-token-1")


async def call(**kwargs: object) -> object:
    async with httpx.AsyncClient() as http:
        return await request_json(
            http,
            "GET",
            URL,
            service="Demo",
            auth=AUTH,
            auth_hint="podpowiedź",
            **kwargs,  # type: ignore[arg-type]
        )


async def test_returns_json_and_sends_basic_auth(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(URL).mock(return_value=httpx.Response(200, json=[{"name": "Draft"}]))
    assert await call() == [{"name": "Draft"}]
    request = route.calls.last.request
    expected = base64.b64encode(b"ktos@example.invalid:test-token-1").decode()
    assert request.headers["Authorization"] == f"Basic {expected}"
    assert request.headers["Accept"] == "application/json"


async def test_sends_params_and_json_body(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(URL).mock(return_value=httpx.Response(200, json={}))
    async with httpx.AsyncClient() as http:
        await request_json(
            http,
            "POST",
            URL,
            service="Demo",
            auth=AUTH,
            auth_hint="x",
            params=[("fields", "+a"), ("fields", "+b")],
            json={"jql": "x"},
        )
    request = route.calls.last.request
    assert request.url.query == b"fields=%2Ba&fields=%2Bb"
    assert json.loads(request.content) == {"jql": "x"}


async def test_no_content_is_none(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(204))
    assert await call() is None


async def test_redirect_is_not_followed(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(
        return_value=httpx.Response(302, headers={"Location": "https://evil.example/x"})
    )
    with pytest.raises(SourceFailure) as info:
        await call()
    assert info.value.kind == ErrorKind.CONFIG
    assert info.value.message == "Demo: HTTP 302"


async def test_not_found_is_config_resource_not_found(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(404, text="SEKRET"))
    with pytest.raises(ResourceNotFound) as info:
        await call()
    assert info.value.kind == ErrorKind.CONFIG
    assert info.value.message == "Demo: HTTP 404"
    assert isinstance(info.value, SourceFailure)


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_failure_has_hint(respx_mock: respx.MockRouter, status: int) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(status, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await call()
    assert info.value.kind == ErrorKind.AUTH
    assert info.value.message == f"Demo: HTTP {status}, podpowiedź"


async def test_rate_limit_keeps_retry_after(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(429, headers={"Retry-After": "120"}))
    with pytest.raises(SourceFailure) as info:
        await call()
    assert info.value.kind == ErrorKind.RATE_LIMIT
    assert info.value.retry_after_s == 120


async def test_server_error_is_network_without_body(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(503, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await call()
    assert info.value.kind == ErrorKind.NETWORK
    assert "SEKRET" not in info.value.message


async def test_connection_error_message_has_no_exception_text(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(URL).mock(side_effect=httpx.ConnectError("SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await call()
    assert info.value.kind == ErrorKind.NETWORK
    assert info.value.message == "Demo: błąd połączenia (ConnectError)"


async def test_html_with_200_is_not_json(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(200, text="<html>SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await call()
    assert info.value.kind == ErrorKind.NETWORK
    assert info.value.message == "Demo: odpowiedź nie jest JSON-em"


async def test_total_timeout(respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(atlassian, "TOTAL_TIMEOUT_S", 0.01)

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return httpx.Response(200, json={})

    respx_mock.get(URL).mock(side_effect=slow)
    with pytest.raises(SourceFailure) as info:
        await call()
    assert info.value.kind == ErrorKind.NETWORK
    assert info.value.message == "Demo: przekroczono czas odpowiedzi"


def test_next_page_url_accepts_own_prefix() -> None:
    url = "https://api.bitbucket.org/2.0/repositories/demo-ws/alpha/pullrequests?page=2"
    assert next_page_url(url, prefix=BITBUCKET_PREFIX, service="Bitbucket") == url


@pytest.mark.parametrize("value", [None, ""])
def test_next_page_url_empty_is_none(value: object) -> None:
    assert next_page_url(value, prefix=BITBUCKET_PREFIX, service="Bitbucket") is None


@pytest.mark.parametrize(
    "value",
    [
        "https://evil.example/2.0/x",
        "http://api.bitbucket.org/2.0/x",
        "https://api.bitbucket.org.evil.example/2.0/x",
        "https://api.bitbucket.org/2.0",
        5,
        ["https://api.bitbucket.org/2.0/x"],
    ],
)
def test_next_page_url_rejects_foreign(value: object) -> None:
    with pytest.raises(SourceFailure) as info:
        next_page_url(value, prefix=BITBUCKET_PREFIX, service="Bitbucket")
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message == "Bitbucket: nieoczekiwany adres następnej strony"


def test_next_page_rejection_logs_host_not_value() -> None:
    from structlog.testing import capture_logs

    value = "https://evil.example/2.0/x?token=SEKRET"
    with capture_logs() as logs, pytest.raises(SourceFailure):
        next_page_url(value, prefix=BITBUCKET_PREFIX, service="Bitbucket")
    assert logs
    assert "SEKRET" not in repr(logs)
    assert "evil.example" in repr(logs)


@pytest.mark.parametrize(
    ("exc", "error", "field"),
    [(KeyError("status"), "KeyError", "status"), (TypeError("SEKRET"), "TypeError", None)],
)
def test_shape_failure_is_internal_with_class_name_only(
    exc: Exception, error: str, field: str | None
) -> None:
    from structlog.testing import capture_logs

    with capture_logs() as logs:
        failure = atlassian.shape_failure(exc, service="Usługa", event="usluga_parse_error")
    assert failure.kind == ErrorKind.INTERNAL
    assert failure.message == f"Usługa: nieoczekiwany kształt odpowiedzi ({error})"
    assert "SEKRET" not in failure.message
    assert [(entry["event"], entry["error"], entry["field"]) for entry in logs] == [
        ("usluga_parse_error", error, field)
    ]
    assert "SEKRET" not in repr(logs)
