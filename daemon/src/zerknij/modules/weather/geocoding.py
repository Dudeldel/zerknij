"""Open-Meteo geocoding (place search by name), without an API key; used by the setup wizard.

The API matches the name against place names in the requested `language` (live check LW1:
"Warszawa" finds the Polish capital with `pl`, not with `en`), so the wizard passes the panel's
language. `admin1` and `country` may be missing from an entry; an entry without a usable name or
coordinates is skipped. Error messages come from constants only (`core.http_errors`).
"""

import asyncio
import math
from dataclasses import dataclass
from typing import Any

import httpx
import structlog

from zerknij.core.errors import SourceFailure
from zerknij.core.http import TIMEOUT, TOTAL_TIMEOUT_S
from zerknij.core.http_errors import check_response, json_body, transport_failure
from zerknij.core.topics import ErrorKind
from zerknij.modules.weather.client import SERVICE

log = structlog.get_logger(__name__)

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"


@dataclass(frozen=True)
class Place:
    name: str
    admin1: str | None
    country: str | None
    latitude: float
    longitude: float


def _coordinate(value: object, limit: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) and -limit <= number <= limit else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _place(entry: object) -> Place | None:
    if not isinstance(entry, dict):
        return None
    name = _text(entry.get("name"))
    latitude = _coordinate(entry.get("latitude"), 90)
    longitude = _coordinate(entry.get("longitude"), 180)
    if name is None or latitude is None or longitude is None:
        return None
    return Place(name, _text(entry.get("admin1")), _text(entry.get("country")), latitude, longitude)


class GeocodingClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def search(self, name: str, *, language: str, count: int = 10) -> list[Place]:
        """Places named like `name`, in the API's order; no `results` key means none."""
        params: dict[str, str | int] = {
            "name": name,
            "count": count,
            "language": language,
            "format": "json",
        }
        try:
            async with asyncio.timeout(TOTAL_TIMEOUT_S):
                response = await self._http.get(GEOCODING_URL, params=params, timeout=TIMEOUT)
        except (httpx.RequestError, TimeoutError) as exc:
            raise transport_failure(exc, SERVICE) from exc
        check_response(response, SERVICE)
        body: Any = json_body(response, SERVICE)
        results = body.get("results", []) if isinstance(body, dict) else None
        if not isinstance(results, list):
            log.warning("geocoding_parse_error", shape=type(body).__name__)
            raise SourceFailure(ErrorKind.INTERNAL, f"{SERVICE}: nieoczekiwany kształt odpowiedzi")
        return [place for place in map(_place, results) if place is not None]
