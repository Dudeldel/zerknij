"""The weather wizard: a place search (Open-Meteo geocoding) that fills the coordinates."""

from collections.abc import Mapping
from typing import Any, cast

import httpx
import pytest
import respx

from tests.helpers.clock import FakeClock
from tests.helpers.platform import fake_platform
from tests.modules.weather.test_geocoding import WARSAW, result
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.i18n import Language, Message
from zerknij.core.setup import ChooseStep, Option, SaveStep, SetupContext
from zerknij.core.store import StateStore
from zerknij.modules.weather import MODULE
from zerknij.modules.weather.geocoding import GEOCODING_URL
from zerknij.modules.weather.setup import SETUP, apply_place, place_options

MARKER = "SEKRET"
WARSAW_UA = result("Warszawa", 48.84032, 37.60627, admin1="obwód doniecki", country="Ukraina")
WARSAW_OHIO = result("Warszawa", 41.4595, -81.64485, country="Stany Zjednoczone")


def context(
    *,
    query: Any = None,
    chosen: Any = None,
    draft: Mapping[str, Any] | None = None,
    language: Language = "pl",
) -> SetupContext:
    inputs: dict[str, Any] = {}
    if query is not None:
        inputs["query"] = query
    if chosen is not None:
        inputs["chosen"] = chosen
    return SetupContext(
        owner="weather",
        draft={} if draft is None else draft,
        draft_secrets={},
        inputs=inputs,
        secrets=None,
        config=None,
        state=None,
        http=httpx.AsyncClient,
        platform=fake_platform(),
        services={},
        store=cast(StateStore, None),
        clock=FakeClock(),
        client_url="http://127.0.0.1:18766",
        language=language,
    )


def found(*entries: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"results": list(entries), "generationtime_ms": 0.4})


def test_manifest_has_the_wizard() -> None:
    assert MODULE.setup is SETUP
    place, save = SETUP.steps
    assert isinstance(place, ChooseStep)
    assert (place.key, place.field, place.multiple, place.search) == ("place", None, False, True)
    assert place.min_query == 2  # the engine says "nothing found" only from 2 characters
    assert place.options is place_options
    assert place.apply is apply_place
    assert save == SaveStep("save")


async def test_options_label_places_with_region_country_and_coordinates(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(GEOCODING_URL).mock(return_value=found(WARSAW, WARSAW_UA, WARSAW_OHIO))
    options = await place_options(context(query="Warszawa"))
    assert options == (
        Option(
            "Warszawa, Mazowieckie, Polska (52.23, 21.01)",
            {"latitude": 52.22977, "longitude": 21.01178},
        ),
        Option(
            "Warszawa, obwód doniecki, Ukraina (48.84, 37.61)",
            {"latitude": 48.84032, "longitude": 37.60627},
        ),
        Option(
            "Warszawa, Stany Zjednoczone (41.46, -81.64)",
            {"latitude": 41.4595, "longitude": -81.64485},
        ),
    )


async def test_label_without_region_or_country(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(GEOCODING_URL).mock(return_value=found(result("Atlantyda", 1.0, -2.5)))
    (option,) = await place_options(context(query="Atlantyda"))
    assert option.label == "Atlantyda (1.00, -2.50)"


async def test_region_equal_to_the_name_is_not_repeated(respx_mock: respx.MockRouter) -> None:
    berlin = result("Berlin", 52.52437, 13.41053, admin1="Berlin", country="Niemcy")
    respx_mock.get(GEOCODING_URL).mock(return_value=found(berlin))
    (option,) = await place_options(context(query="Berlin"))
    assert option.label == "Berlin, Niemcy (52.52, 13.41)"


@pytest.mark.parametrize("language", ["pl", "en"])
async def test_search_follows_the_panel_language(
    respx_mock: respx.MockRouter, language: Language
) -> None:
    route = respx_mock.get(GEOCODING_URL).mock(return_value=found(WARSAW))
    await place_options(context(query="  Warszawa ", language=language))
    params = route.calls.last.request.url.params
    assert (params["name"], params["language"], params["count"]) == ("Warszawa", language, "10")


@pytest.mark.parametrize("query", [None, "", "W", "  W  ", 7, ["Warszawa"]])
async def test_a_short_or_missing_query_makes_no_request(
    respx_mock: respx.MockRouter, query: Any
) -> None:
    route = respx_mock.get(GEOCODING_URL).mock(return_value=found(WARSAW))
    assert await place_options(context(query=query)) == ()
    assert not route.called


async def test_the_saved_place_is_preselected(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(GEOCODING_URL).mock(return_value=found(WARSAW_UA, WARSAW, WARSAW_OHIO))
    # Coordinates typed by hand (docs/setup.md) match the search result to two decimals.
    draft = {"latitude": 52.2297, "longitude": 21.0122, "interval_s": 900}
    options = await place_options(context(query="Warszawa", draft=draft))
    assert [option.selected for option in options] == [False, True, False]


@pytest.mark.parametrize(
    "draft",
    [{}, {"latitude": 52.0, "longitude": 21.0}, {"latitude": "52.23", "longitude": 21.01}],
)
async def test_nothing_preselected_without_a_matching_place(
    respx_mock: respx.MockRouter, draft: dict[str, Any]
) -> None:
    respx_mock.get(GEOCODING_URL).mock(return_value=found(WARSAW, WARSAW_UA))
    options = await place_options(context(query="Warszawa", draft=draft))
    assert not any(option.selected for option in options)


async def test_only_one_option_is_preselected(respx_mock: respx.MockRouter) -> None:
    twin = result("Warszawa", 52.231, 21.009, admin1="Mazowieckie", country="Polska")
    respx_mock.get(GEOCODING_URL).mock(return_value=found(WARSAW, twin))
    draft = {"latitude": 52.22977, "longitude": 21.01178}
    options = await place_options(context(query="Warszawa", draft=draft))
    assert [option.selected for option in options] == [True, False]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, json={"reason": MARKER}),
        httpx.Response(400, json={"error": True, "reason": MARKER}),
        httpx.Response(200, text=f"<html>{MARKER}</html>"),
        httpx.Response(200, json={"results": MARKER}),
    ],
)
async def test_search_errors_carry_constant_messages(
    respx_mock: respx.MockRouter, response: httpx.Response
) -> None:
    respx_mock.get(GEOCODING_URL).mock(return_value=response)
    with pytest.raises(SourceFailure) as info:
        await place_options(context(query="Warszawa"))
    assert info.value.message.startswith("Open-Meteo: ")
    assert MARKER not in info.value.message


async def test_a_connection_error_carries_a_constant_message(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(GEOCODING_URL).mock(side_effect=httpx.ConnectError(MARKER))
    with pytest.raises(SourceFailure) as info:
        await place_options(context(query="Warszawa"))
    assert info.value.message == "Open-Meteo: błąd połączenia (ConnectError)"


async def test_apply_sets_the_coordinates() -> None:
    chosen = {"latitude": 52.22977, "longitude": 21.01178}
    outcome = await apply_place(context(chosen=chosen, draft={"interval_s": 600}))
    assert outcome.ok is True
    assert outcome.lines == ()
    assert dict(outcome.draft) == {"latitude": 52.22977, "longitude": 21.01178}


async def test_apply_accepts_integer_coordinates() -> None:
    outcome = await apply_place(context(chosen={"latitude": 52, "longitude": -21}))
    assert dict(outcome.draft) == {"latitude": 52.0, "longitude": -21.0}


@pytest.mark.parametrize(
    "chosen",
    [
        None,
        "Warszawa",
        [52.2, 21.0],
        {"latitude": 52.2},
        {"latitude": "52.2", "longitude": 21.0},
        {"latitude": True, "longitude": 21.0},
        {"latitude": 91.0, "longitude": 21.0},
        {"latitude": 52.2, "longitude": -180.5},
    ],
)
async def test_apply_without_a_valid_place_fails(chosen: Any) -> None:
    outcome = await apply_place(context(chosen=chosen))
    assert outcome.ok is False
    assert outcome.draft == {}
    assert outcome.lines == (
        Check.from_message(
            "weather.setup.place.title", False, Message("weather.setup.place.not_chosen")
        ),
    )
