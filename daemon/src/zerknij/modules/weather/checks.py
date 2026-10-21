"""`doctor` line of the weather module: one forecast read now."""

from zerknij.core.checks import Check
from zerknij.core.clock import Clock
from zerknij.core.errors import SourceFailure
from zerknij.modules.weather.client import OpenMeteoClient
from zerknij.modules.weather.config import WeatherConfig
from zerknij.modules.weather.source import parse_forecast


async def check_weather(
    client: OpenMeteoClient, config: WeatherConfig, clock: Clock
) -> list[Check]:
    try:
        raw = await client.forecast(config.latitude, config.longitude)
        data = parse_forecast(raw, clock.now())
    except SourceFailure as exc:
        return [Check.plain("pogoda", False, exc.message)]
    return [Check.plain("pogoda", True, f"{data.temp_c:.1f} °C, {data.description}")]
