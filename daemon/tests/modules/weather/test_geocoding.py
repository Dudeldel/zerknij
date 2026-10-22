"""Open-Meteo geocoding client: request parameters, places, failures without response text."""

from typing import Any

import httpx
import pytest
import respx

from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.modules.weather.geocoding import GEOCODING_URL, GeocodingClient, Place

MARKER = "SEKRET"


def result(name: str, latitude: float, longitude: float, **extra: Any) -> dict[str, Any]:
    """One entry of `results` as the API sends it (keys as recorded by LW1)."""
    return {
        "id": 756135,
        "name": name,
        "latitude": latitude,
        "longitude": longitude,
        "elevation": 94.0,
        "feature_code": "PPLC",
        "country_code": "PL",
        "timezone": "Europe/Warsaw",
        **extra,
    }


WARSAW = result("Warszawa", 52.22977, 21.01178, admin1="Mazowieckie", country="Polska")


async def search(name: str = "Warszawa", **kwargs: Any) -> list[Place]:
    async with httpx.AsyncClient() as http:
        return await GeocodingClient(http).search(name, language="pl", **kwargs)


def test_url() -> None:
    assert GEOCODING_URL == "https://geocoding-api.open-meteo.com/v1/search"


async def test_search_sends_name_language_and_count(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(GEOCODING_URL).mock(
        return_value=httpx.Response(200, json={"results": [WARSAW], "generationtime_ms": 0.5})
    )
    async with httpx.AsyncClient() as http:
        places = await GeocodingClient(http).search("Warszawa", language="en", count=5)
    assert places == [Place("Warszawa", "Mazowieckie", "Polska", 52.22977, 21.01178)]
    params = route.calls.last.request.url.params
    assert dict(params) == {"name": "Warszawa", "language": "en", "count": "5", "format": "json"}


async def test_default_count_is_ten(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(GEOCODING_URL).mock(return_value=httpx.Response(200, json={}))
    await search()
    assert route.calls.last.request.url.params["count"] == "10"


async def test_no_results_key_is_no_places(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(GEOCODING_URL).mock(
        return_value=httpx.Response(200, json={"generationtime_ms": 0.3})
    )
    assert await search() == []


async def test_missing_admin1_and_country_are_none(respx_mock: respx.MockRouter) -> None:
    bare = result("Warszawa", 41.4595, -81.64485)
    respx_mock.get(GEOCODING_URL).mock(return_value=httpx.Response(200, json={"results": [bare]}))
    assert await search() == [Place("Warszawa", None, None, 41.4595, -81.64485)]


async def test_malformed_entries_are_skipped(respx_mock: respx.MockRouter) -> None:
    entries = [
        "not an object",
        {"name": "Bez współrzędnych"},
        result("Zła szerokość", 91.0, 10.0),
        result("Zła długość", 10.0, 181.0),
        result("Napis", "52.2", 21.0),
        result("Logiczna", True, 21.0),
        result("", 10.0, 10.0),
        result("Obca", 10.0, 10.0, admin1=7, country=["x"]),
        WARSAW,
    ]
    respx_mock.get(GEOCODING_URL).mock(return_value=httpx.Response(200, json={"results": entries}))
    places = await search()
    assert places == [
        Place("Obca", None, None, 10.0, 10.0),
        Place("Warszawa", "Mazowieckie", "Polska", 52.22977, 21.01178),
    ]


@pytest.mark.parametrize("body", [[], {"results": "nie lista"}, "tekst"])
async def test_unexpected_shape_is_a_constant_failure(
    respx_mock: respx.MockRouter, body: Any
) -> None:
    respx_mock.get(GEOCODING_URL).mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(SourceFailure) as info:
        await search()
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message == "Open-Meteo: nieoczekiwany kształt odpowiedzi"


@pytest.mark.parametrize(
    ("status", "kind"),
    [(503, ErrorKind.NETWORK), (429, ErrorKind.RATE_LIMIT), (400, ErrorKind.CONFIG)],
)
async def test_http_errors_without_response_text(
    respx_mock: respx.MockRouter, status: int, kind: ErrorKind
) -> None:
    respx_mock.get(GEOCODING_URL).mock(
        return_value=httpx.Response(status, json={"reason": MARKER, "error": True})
    )
    with pytest.raises(SourceFailure) as info:
        await search()
    assert info.value.kind == kind
    assert info.value.message.startswith("Open-Meteo: HTTP ")
    assert MARKER not in info.value.message


async def test_non_json_body(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(GEOCODING_URL).mock(return_value=httpx.Response(200, text=f"<p>{MARKER}</p>"))
    with pytest.raises(SourceFailure) as info:
        await search()
    assert info.value.message == "Open-Meteo: odpowiedź nie jest JSON-em"


async def test_timeout_and_connection_errors(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(GEOCODING_URL).mock(side_effect=httpx.ConnectTimeout(MARKER))
    with pytest.raises(SourceFailure) as info:
        await search()
    assert info.value.kind == ErrorKind.NETWORK
    assert MARKER not in info.value.message
    respx_mock.get(GEOCODING_URL).mock(side_effect=httpx.ConnectError(MARKER))
    with pytest.raises(SourceFailure) as info:
        await search()
    assert info.value.message == "Open-Meteo: błąd połączenia (ConnectError)"
