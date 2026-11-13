"""Weather from Open-Meteo (the reference module: later modules follow its layout)."""

from functools import partial

from zerknij.core.modules import (
    DefaultPlacement,
    Module,
    ModuleContext,
    ModuleParts,
    TopicSpec,
    WidgetSpec,
    fixed_topics,
)
from zerknij.core.sections import SecretsModel
from zerknij.modules.weather.checks import check_weather
from zerknij.modules.weather.client import OpenMeteoClient
from zerknij.modules.weather.config import WEATHER_SECTION, WeatherConfig
from zerknij.modules.weather.setup import SETUP
from zerknij.modules.weather.source import WeatherData, WeatherSource

__all__ = ["MODULE", "WEATHER_SECTION"]


def _build(ctx: ModuleContext[WeatherConfig, SecretsModel]) -> ModuleParts:
    client = OpenMeteoClient(ctx.http())
    return ModuleParts(
        sources=[WeatherSource(client, ctx.config, ctx.clock)],
        checks=[partial(check_weather, client, ctx.config, ctx.clock)],
    )


MODULE: Module[WeatherConfig, SecretsModel] = Module(
    id="weather",
    name="Pogoda",
    package=__name__,
    section=WEATHER_SECTION,
    build=_build,
    topics=(TopicSpec("weather", WeatherData, lock="visible"),),
    widgets=(
        WidgetSpec(
            "weather_now",
            fixed_topics("weather"),
            (3, 2),
            (6, 4),
            defaults=(DefaultPlacement("start", 2),),
        ),
        WidgetSpec(
            "weather_hours",
            fixed_topics("weather"),
            (3, 2),
            (6, 2),
            defaults=(DefaultPlacement("start", 3),),
        ),
    ),
    setup=SETUP,
)
