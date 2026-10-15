"""`weather` topic (spec §7.3)."""

from datetime import datetime, timedelta, timezone
from typing import Any

import structlog
from pydantic import BaseModel

from zerknij.core.clock import TZ, Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import PollingSource
from zerknij.core.topics import ErrorKind
from zerknij.modules.weather.client import OpenMeteoClient
from zerknij.modules.weather.config import WeatherConfig

log = structlog.get_logger(__name__)

HOURS_AHEAD = 12

WMO_PL = {
    0: "bezchmurnie",
    1: "przeważnie bezchmurnie",
    2: "częściowe zachmurzenie",
    3: "pochmurno",
    45: "mgła",
    48: "mgła osadzająca szadź",
    51: "słaba mżawka",
    53: "mżawka",
    55: "gęsta mżawka",
    56: "słaba marznąca mżawka",
    57: "gęsta marznąca mżawka",
    61: "słaby deszcz",
    63: "deszcz",
    65: "ulewny deszcz",
    66: "słaby marznący deszcz",
    67: "intensywny marznący deszcz",
    71: "słaby śnieg",
    73: "śnieg",
    75: "intensywny śnieg",
    77: "ziarnisty śnieg",
    80: "słabe przelotne opady",
    81: "przelotne opady",
    82: "gwałtowne ulewy",
    85: "przelotny śnieg",
    86: "intensywny przelotny śnieg",
    95: "burza",
    96: "burza z gradem",
    99: "burza z silnym gradem",
}


class WeatherHour(BaseModel):
    time: str
    temp_c: float
    weather_code: int
    precip_prob_pct: int | None


class WeatherToday(BaseModel):
    min_c: float
    max_c: float
    precip_prob_pct: int | None
    sunrise: str
    sunset: str


class WeatherData(BaseModel):
    temp_c: float
    apparent_c: float
    weather_code: int
    description: str
    is_day: bool
    wind_kmh: float
    today: WeatherToday
    hours: list[WeatherHour]


def _local_iso(value: str, offset: timezone) -> str:
    """Time from the response as ISO 8601 with a timezone (spec §5.4)."""
    return datetime.fromisoformat(value).replace(tzinfo=offset).astimezone(TZ).isoformat()


def parse_forecast(raw: dict[str, Any], now: datetime) -> WeatherData:
    try:
        current = raw["current"]
        daily = raw["daily"]
        hourly = raw["hourly"]
        code = int(current["weather_code"])
        # Open-Meteo writes all times with a single offset `utc_offset_seconds`, also after a clock
        # change within the forecast window (verified against the API for 2025-10 and 2026-03). From
        # it we reconstruct the real moment, and `astimezone(TZ)` gives the offset proper for each
        # hour.
        offset = timezone(timedelta(seconds=int(raw["utc_offset_seconds"])))
        now_ts = now.timestamp()
        hours: list[WeatherHour] = []
        rows = zip(
            hourly["time"],
            hourly["temperature_2m"],
            hourly["weather_code"],
            hourly["precipitation_probability"],
            strict=True,
        )
        for time, temp, hour_code, precip in rows:
            # By moments, not by clock readings: in the repeated hour in autumn the latter are
            # ambiguous (datetimes with the same tzinfo are compared without `fold`).
            when = datetime.fromisoformat(time).replace(tzinfo=offset)
            if when.timestamp() > now_ts and len(hours) < HOURS_AHEAD:
                hours.append(
                    WeatherHour(
                        time=when.astimezone(TZ).isoformat(),
                        temp_c=float(temp),
                        weather_code=int(hour_code),
                        precip_prob_pct=None if precip is None else int(precip),
                    )
                )
        precip_today = daily["precipitation_probability_max"][0]
        return WeatherData(
            temp_c=float(current["temperature_2m"]),
            apparent_c=float(current["apparent_temperature"]),
            weather_code=code,
            description=WMO_PL.get(code, f"kod pogody {code}"),
            is_day=bool(current["is_day"]),
            wind_kmh=float(current["wind_speed_10m"]),
            today=WeatherToday(
                min_c=float(daily["temperature_2m_min"][0]),
                max_c=float(daily["temperature_2m_max"][0]),
                precip_prob_pct=None if precip_today is None else int(precip_today),
                sunrise=_local_iso(daily["sunrise"][0], offset),
                sunset=_local_iso(daily["sunset"][0], offset),
            ),
            hours=hours,
        )
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        # Details only to the log: the message goes to `health`, which is visible while locked.
        log.warning("weather_parse_error", exc_info=exc)
        raise SourceFailure(
            ErrorKind.INTERNAL,
            f"Open-Meteo: nieoczekiwany kształt odpowiedzi ({type(exc).__name__})",
        ) from exc


class WeatherSource(PollingSource):
    topic = "weather"

    def __init__(self, client: OpenMeteoClient, config: WeatherConfig, clock: Clock) -> None:
        self._client = client
        self._config = config
        self._clock = clock

    async def poll(self) -> WeatherData:
        raw = await self._client.forecast(self._config.latitude, self._config.longitude)
        return parse_forecast(raw, self._clock.now())

    def interval(self) -> float:
        return self._config.interval_s
