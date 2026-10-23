"""The weather wizard: search a place by name, take its coordinates, save.

The search goes to Open-Meteo geocoding in the panel's language (live check LW1). A query
shorter than `MIN_QUERY` characters makes no request. The saved (or drafted) coordinates mark the
first place within `SAME_PLACE_DEG` of them as chosen, so coordinates typed by hand match the
search result too. A search error is the client's `SourceFailure`, whose constant-only message
the wizard engine shows as the step's line.
"""

from typing import Any

from zerknij.core.checks import Check
from zerknij.core.i18n import Message
from zerknij.core.setup import (
    JSON,
    ChooseStep,
    Option,
    SaveStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
)
from zerknij.modules.weather.geocoding import GeocodingClient, Place

MIN_QUERY = 2
# About 500 m: the two decimals the option label shows.
SAME_PLACE_DEG = 0.005


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _coordinates(raw: object) -> tuple[float, float] | None:
    """`(latitude, longitude)` from a mapping with both in range, else None."""
    if not isinstance(raw, dict):
        return None
    latitude = _number(raw.get("latitude"))
    longitude = _number(raw.get("longitude"))
    if latitude is None or longitude is None:
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return latitude, longitude


def place_label(place: Place) -> str:
    """`Warszawa, Mazowieckie, Polska (52.23, 21.01)`: the region and the country when known,
    the region not when it repeats the name."""
    parts = [place.name]
    if place.admin1 is not None and place.admin1 != place.name:
        parts.append(place.admin1)
    if place.country is not None:
        parts.append(place.country)
    return f"{', '.join(parts)} ({place.latitude:.2f}, {place.longitude:.2f})"


def _near(place: Place, saved: tuple[float, float]) -> bool:
    return (
        abs(place.latitude - saved[0]) < SAME_PLACE_DEG
        and abs(place.longitude - saved[1]) < SAME_PLACE_DEG
    )


async def place_options(ctx: SetupContext) -> tuple[Option, ...]:
    query = ctx.inputs.get("query")
    name = query.strip() if isinstance(query, str) else ""
    if len(name) < MIN_QUERY:
        return ()
    async with ctx.http() as http:
        places = await GeocodingClient(http).search(name, language=ctx.language)
    saved = _coordinates(dict(ctx.draft))
    chosen = next((p for p in places if saved is not None and _near(p, saved)), None)
    options = []
    for place in places:
        value: dict[str, JSON] = {"latitude": place.latitude, "longitude": place.longitude}
        options.append(Option(place_label(place), value, selected=place is chosen))
    return tuple(options)


async def apply_place(ctx: SetupContext) -> StepOutcome:
    chosen: Any = ctx.inputs.get("chosen")
    coordinates = _coordinates(chosen)
    if coordinates is None:
        line = Check.from_message(
            "weather.setup.place.title", False, Message("weather.setup.place.not_chosen")
        )
        return StepOutcome(ok=False, lines=(line,))
    latitude, longitude = coordinates
    return StepOutcome(ok=True, draft={"latitude": latitude, "longitude": longitude})


SETUP = SetupSpec(
    steps=(
        ChooseStep("place", place_options, search=True, apply=apply_place, min_query=MIN_QUERY),
        SaveStep("save"),
    )
)
