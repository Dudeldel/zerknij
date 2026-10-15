"""The `weather` config section."""

from pydantic import Field

from zerknij.core.model import Strict
from zerknij.core.sections import SecretsModel, SectionSpec


class WeatherConfig(Strict):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    interval_s: float = Field(default=900, ge=60)


WEATHER_SECTION: SectionSpec[WeatherConfig, SecretsModel] = SectionSpec(
    id="weather", model=WeatherConfig
)
