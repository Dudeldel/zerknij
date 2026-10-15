"""Open-Meteo client: request parameters and failures without response text."""

import asyncio

import httpx
import pytest
import respx

from tests.modules.weather.test_source import forecast
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.modules.weather import client
from zerknij.modules.weather.client import FORECAST_URL, OpenMeteoClient


async def test_client_sends_expected_params(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    async with httpx.AsyncClient() as http:
        raw = await OpenMeteoClient(http).forecast(52.2297, 21.0122)
    assert raw["current"]["temperature_2m"] == 15.9
    params = route.calls.last.request.url.params
    assert params["latitude"] == "52.2297"
    assert params["timezone"] == "Europe/Warsaw"
    assert params["forecast_days"] == "2"


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (503, ErrorKind.NETWORK),
        (429, ErrorKind.RATE_LIMIT),
        (400, ErrorKind.CONFIG),
        (404, ErrorKind.CONFIG),
        (408, ErrorKind.NETWORK),
        (425, ErrorKind.NETWORK),
        (401, ErrorKind.AUTH),
    ],
)
async def test_client_http_errors(
    respx_mock: respx.MockRouter, status: int, kind: ErrorKind
) -> None:
    respx_mock.get(FORECAST_URL).mock(
        return_value=httpx.Response(status, headers={"Retry-After": "120"}, text="treść")
    )
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await OpenMeteoClient(http).forecast(52.2, 21.0)
    assert info.value.kind == kind
    assert "treść" not in info.value.message
    if kind == ErrorKind.RATE_LIMIT:
        assert info.value.retry_after_s == 120


async def test_client_timeout_is_network_failure(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(FORECAST_URL).mock(side_effect=httpx.ConnectTimeout("timeout"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await OpenMeteoClient(http).forecast(52.2, 21.0)
    assert info.value.kind == ErrorKind.NETWORK
    assert "przekroczono" in info.value.message


async def test_client_connection_error_message_has_no_exception_text(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(FORECAST_URL).mock(side_effect=httpx.ConnectError("SEKRET host"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await OpenMeteoClient(http).forecast(52.2, 21.0)
    assert info.value.kind == ErrorKind.NETWORK
    assert info.value.message == "Open-Meteo: błąd połączenia (ConnectError)"
    assert "SEKRET" not in info.value.message


async def test_client_total_timeout_is_network_failure(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "TOTAL_TIMEOUT_S", 0.01)

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return httpx.Response(200, json=forecast())

    respx_mock.get(FORECAST_URL).mock(side_effect=slow)
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await OpenMeteoClient(http).forecast(52.2, 21.0)
    assert info.value.kind == ErrorKind.NETWORK
    assert info.value.message == "Open-Meteo: przekroczono czas odpowiedzi"


async def test_client_non_json_body_is_network_failure(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, text="<html>SEKRET"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await OpenMeteoClient(http).forecast(52.2, 21.0)
    assert info.value.kind == ErrorKind.NETWORK
    assert info.value.message == "Open-Meteo: odpowiedź nie jest JSON-em"


async def test_client_corrupt_encoding_is_network_failure(respx_mock: respx.MockRouter) -> None:
    body = httpx.ByteStream(b"SEKRET, nie gzip")
    respx_mock.get(FORECAST_URL).mock(
        return_value=httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=body)
    )
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await OpenMeteoClient(http).forecast(52.2, 21.0)
    assert info.value.message == "Open-Meteo: błąd połączenia (DecodingError)"
