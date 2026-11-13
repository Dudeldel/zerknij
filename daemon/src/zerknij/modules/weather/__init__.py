"""Weather from Open-Meteo (the reference module: later modules follow its layout)."""

from functools import partial

from zerknij.core.modules import Module, ModuleContext, ModuleParts, TopicSpec
from zerknij.core.preview import preview
from zerknij.core.sections import SecretsModel
from zerknij.core.views import TEXT_CHARS, ValueView
from zerknij.modules.weather.checks import check_weather
from zerknij.modules.weather.client import OpenMeteoClient
from zerknij.modules.weather.config import WEATHER_SECTION, WeatherConfig
from zerknij.modules.weather.setup import SETUP
from zerknij.modules.weather.source import WeatherData, WeatherSource

__all__ = ["MODULE", "WEATHER_SECTION"]


def weather_value(data: WeatherData) -> ValueView:
    """The `value` view: the current temperature, rounded, with the description."""
    return ValueView(
        label="Pogoda", value=f"{round(data.temp_c)}°", detail=preview(data.description, TEXT_CHARS)
    )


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
    topics=(TopicSpec("weather", WeatherData, lock="visible", views={"value": weather_value}),),
    setup=SETUP,
)
