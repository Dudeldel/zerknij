"""Client of the module template: bearer token, payload, and failures without response text."""

import httpx
import pytest
import respx
from pydantic import SecretStr

from tests.modules._template.test_source import URL, item, status_body
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.modules._template.client import ExampleClient

TOKEN = SecretStr("t" * 24)


async def test_fetch_status_returns_the_payload(respx_mock: respx.MockRouter) -> None:
    body = status_body(item(1), item(2))
    route = respx_mock.get(URL).mock(return_value=httpx.Response(200, json=body))
    async with httpx.AsyncClient() as http:
        assert await ExampleClient(http, URL, TOKEN).fetch_status() == body
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {'t' * 24}"


async def test_unauthorized_is_an_auth_failure_without_the_body(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(401, text="SEKRET"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await ExampleClient(http, URL, TOKEN).fetch_status()
    assert info.value.kind == ErrorKind.AUTH
    assert info.value.message == "Example: HTTP 401"


async def test_timeout_is_a_network_failure(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(side_effect=httpx.ConnectTimeout("SEKRET"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await ExampleClient(http, URL, TOKEN).fetch_status()
    assert info.value.kind == ErrorKind.NETWORK
    assert info.value.message == "Example: przekroczono czas odpowiedzi"


async def test_connection_error_names_only_the_exception_class(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(URL).mock(side_effect=httpx.ConnectError("SEKRET host"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await ExampleClient(http, URL, TOKEN).fetch_status()
    assert info.value.message == "Example: błąd połączenia (ConnectError)"


async def test_non_json_body_is_a_network_failure(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(200, text="<html>SEKRET"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await ExampleClient(http, URL, TOKEN).fetch_status()
    assert info.value.message == "Example: odpowiedź nie jest JSON-em"
