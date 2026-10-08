import asyncio
from datetime import datetime
from typing import Any

import httpx
import pytest
import respx

from deskstation.config import WeatherConfig
from deskstation.core.clock import TZ
from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations import openmeteo
from deskstation.integrations.openmeteo import FORECAST_URL, OpenMeteoClient
from deskstation.sources.weather import WeatherSource, parse_forecast
from tests.helpers.clock import FakeClock

NOW = datetime(2026, 9, 29, 10, 45, tzinfo=TZ)


def forecast() -> dict[str, Any]:
    """Skrócona prawdziwa odpowiedź Open-Meteo (Warszawa, 2026-09-29)."""
    return {
        "latitude": 52.23009,
        "longitude": 21.017075,
        "utc_offset_seconds": 7200,
        "timezone": "Europe/Warsaw",
        "current": {
            "time": "2026-09-29T10:45",
            "interval": 900,
            "temperature_2m": 15.9,
            "apparent_temperature": 14.3,
            "weather_code": 0,
            "is_day": 1,
            "wind_speed_10m": 9.0,
        },
        "hourly": {
            "time": [
                "2026-09-29T09:00",
                "2026-09-29T10:00",
                "2026-09-29T11:00",
                "2026-09-29T12:00",
            ],
            "temperature_2m": [13.1, 15.0, 16.4, 17.8],
            "weather_code": [0, 0, 1, 2],
            "precipitation_probability": [0, 0, None, 5],
        },
        "daily": {
            "time": ["2026-09-29", "2026-09-30"],
            "temperature_2m_max": [20.1, 20.6],
            "temperature_2m_min": [9.5, 10.2],
            "precipitation_probability_max": [0, 0],
            "sunrise": ["2026-09-29T06:33", "2026-09-30T06:35"],
            "sunset": ["2026-09-29T18:18", "2026-09-30T18:15"],
        },
    }


def test_parse_forecast() -> None:
    data = parse_forecast(forecast(), NOW)
    assert data.temp_c == 15.9
    assert data.apparent_c == 14.3
    assert data.description == "bezchmurnie"
    assert data.is_day is True
    assert data.wind_kmh == 9.0
    assert (data.today.min_c, data.today.max_c) == (9.5, 20.1)
    assert data.today.sunrise == "2026-09-29T06:33:00+02:00"
    assert data.today.sunset == "2026-09-29T18:18:00+02:00"
    assert [hour.time for hour in data.hours] == [
        "2026-09-29T11:00:00+02:00",
        "2026-09-29T12:00:00+02:00",
    ]
    assert data.hours[0].precip_prob_pct is None
    assert data.hours[1].weather_code == 2


def test_unknown_weather_code_gets_generic_description() -> None:
    raw = forecast()
    raw["current"]["weather_code"] = 42
    assert parse_forecast(raw, NOW).description == "kod pogody 42"


def test_unexpected_shape_is_internal_failure() -> None:
    with pytest.raises(SourceFailure) as info:
        parse_forecast({"current": {}}, NOW)
    assert info.value.kind == ErrorKind.INTERNAL


def test_unexpected_shape_message_has_no_response_text() -> None:
    raw = forecast()
    raw["hourly"]["temperature_2m"][2] = "SEKRET"
    with pytest.raises(SourceFailure) as info:
        parse_forecast(raw, NOW)
    assert info.value.message == "Open-Meteo: nieoczekiwany kształt odpowiedzi (ValueError)"
    assert "SEKRET" not in info.value.message


def hourly(times: list[str]) -> dict[str, list[Any]]:
    n = len(times)
    return {
        "time": times,
        "temperature_2m": [5.0] * n,
        "weather_code": [0] * n,
        "precipitation_probability": [0] * n,
    }


@pytest.mark.parametrize(
    ("offset_s", "labels", "now", "expected"),
    [
        # Jesień: 03:00 CEST -> 02:00 CET; Open-Meteo trzyma +02:00 dla całej odpowiedzi.
        (
            7200,
            ["2026-10-25T01:00", "2026-10-25T02:00", "2026-10-25T03:00", "2026-10-25T04:00"],
            datetime(2026, 10, 25, 0, 30, tzinfo=TZ),
            [
                "2026-10-25T01:00:00+02:00",
                "2026-10-25T02:00:00+02:00",
                "2026-10-25T02:00:00+01:00",
                "2026-10-25T03:00:00+01:00",
            ],
        ),
        # Wiosna: 02:00 CET -> 03:00 CEST; etykieta 02:00 przy +01:00 to już 03:00 CEST.
        (
            3600,
            ["2026-03-29T01:00", "2026-03-29T02:00", "2026-03-29T03:00"],
            datetime(2026, 3, 29, 0, 30, tzinfo=TZ),
            ["2026-03-29T01:00:00+01:00", "2026-03-29T03:00:00+02:00", "2026-03-29T04:00:00+02:00"],
        ),
        # Pierwsza 02:30 (CEST): druga 02:00 (CET) jest jeszcze przed nami.
        (
            7200,
            ["2026-10-25T02:00", "2026-10-25T03:00", "2026-10-25T04:00"],
            datetime(2026, 10, 25, 2, 30, tzinfo=TZ),
            ["2026-10-25T02:00:00+01:00", "2026-10-25T03:00:00+01:00"],
        ),
        # Druga 02:30 (CET): etykieta 03:00 przy +02:00 to 02:00 CET, już minęła.
        (
            7200,
            ["2026-10-25T02:00", "2026-10-25T03:00", "2026-10-25T04:00"],
            datetime(2026, 10, 25, 2, 30, tzinfo=TZ, fold=1),
            ["2026-10-25T03:00:00+01:00"],
        ),
    ],
)
def test_hours_across_dst_change(
    offset_s: int, labels: list[str], now: datetime, expected: list[str]
) -> None:
    raw = forecast()
    raw["utc_offset_seconds"] = offset_s
    raw["hourly"] = hourly(labels)
    assert [hour.time for hour in parse_forecast(raw, now).hours] == expected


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
    monkeypatch.setattr(openmeteo, "TOTAL_TIMEOUT_S", 0.01)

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


async def test_weather_source(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    config = WeatherConfig(latitude=52.2297, longitude=21.0122, interval_s=600)
    async with httpx.AsyncClient() as http:
        source = WeatherSource(OpenMeteoClient(http), config, FakeClock(NOW))
        data = await source.poll()
    assert data.temp_c == 15.9
    assert source.interval() == 600
