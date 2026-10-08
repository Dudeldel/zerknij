"""Klient Open-Meteo (spec §7.3), bez klucza API."""

import asyncio
from typing import Any

import httpx

from deskstation.core.clock import TZ_NAME
from deskstation.integrations.http_client import TIMEOUT, TOTAL_TIMEOUT_S
from deskstation.integrations.http_errors import check_response, json_body, transport_failure

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
SERVICE = "Open-Meteo"


class OpenMeteoClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def forecast(self, latitude: float, longitude: float) -> dict[str, Any]:
        params: dict[str, str | float | int] = {
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m,apparent_temperature,weather_code,is_day,wind_speed_10m",
            "hourly": "temperature_2m,weather_code,precipitation_probability",
            "daily": (
                "temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset"
            ),
            "timezone": TZ_NAME,
            "forecast_days": 2,
        }
        try:
            async with asyncio.timeout(TOTAL_TIMEOUT_S):
                response = await self._http.get(FORECAST_URL, params=params, timeout=TIMEOUT)
        except (httpx.RequestError, TimeoutError) as exc:
            raise transport_failure(exc, SERVICE) from exc
        check_response(response, SERVICE)
        body: dict[str, Any] = json_body(response, SERVICE)
        return body
