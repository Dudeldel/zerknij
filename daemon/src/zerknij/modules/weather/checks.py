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
        return [Check("weather.check_name", False, "check.message", {"message": exc.message})]
    params = {"temp": f"{data.temp_c:.1f}", "description": data.description}
    return [Check("weather.check_name", True, "weather.check_forecast", params)]
