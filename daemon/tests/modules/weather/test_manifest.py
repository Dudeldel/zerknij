"""Manifest of the weather module, asserted field by field."""

from zerknij.core.modules import DefaultPlacement, TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.weather import MODULE, weather_value
from zerknij.modules.weather.config import WEATHER_SECTION, WeatherConfig
from zerknij.modules.weather.setup import SETUP
from zerknij.modules.weather.source import WeatherData


def test_manifest() -> None:
    assert MODULE.id == "weather"
    assert MODULE.name == "Pogoda"
    assert MODULE.section is WEATHER_SECTION
    assert WEATHER_SECTION.id == "weather"
    assert WEATHER_SECTION.model is WeatherConfig
    assert WEATHER_SECTION.default_enabled is False
    assert WEATHER_SECTION.secrets_model is None
    assert MODULE.topics == (
        TopicSpec("weather", WeatherData, lock="visible", views={"value": weather_value}),
    )
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()
    assert MODULE.setup is SETUP


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES


def test_manifest_widgets() -> None:
    assert [
        (w.type, w.topics({}), w.min_size, w.max_size, w.options, w.defaults)
        for w in MODULE.widgets
    ] == [
        ("weather_now", ("weather",), (3, 2), (6, 4), None, (DefaultPlacement("start", 2),)),
        ("weather_hours", ("weather",), (3, 2), (6, 2), None, (DefaultPlacement("start", 3),)),
    ]
