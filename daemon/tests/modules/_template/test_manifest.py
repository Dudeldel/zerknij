"""Manifest of the module template, asserted field by field, with its config and secrets."""

import pytest
from pydantic import SecretStr, ValidationError

from zerknij.contracts.browser import URL_OPENER
from zerknij.core.modules import TopicSpec
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE
from zerknij.modules._template import MODULE
from zerknij.modules._template.config import EXAMPLE_SECTION, ExampleConfig
from zerknij.modules._template.secrets import ExampleSecrets
from zerknij.modules._template.source import ExampleData, example_count


def test_manifest() -> None:
    assert MODULE.id == "example"
    assert MODULE.name == "Przykład"
    assert MODULE.section is EXAMPLE_SECTION
    assert EXAMPLE_SECTION.id == "example"
    assert EXAMPLE_SECTION.model is ExampleConfig
    assert EXAMPLE_SECTION.default_enabled is False
    assert EXAMPLE_SECTION.secrets_model is ExampleSecrets
    assert EXAMPLE_SECTION.required_secrets(ExampleConfig()) == ("api_token",)
    assert MODULE.topics == (
        TopicSpec("example", ExampleData, lock="counter", count=example_count),
    )
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == (URL_OPENER,)
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()


def test_counter() -> None:
    assert example_count({"count": 7, "items": []}) == 7


def test_never_registered() -> None:
    assert TEMPLATE_MODULE is MODULE
    assert MODULE not in BUILTIN_MODULES


def test_config_defaults() -> None:
    config = ExampleConfig()
    assert config.url == "https://api.example.com/status"
    assert config.interval_s == 300


@pytest.mark.parametrize("url", ["ftp://api.example.com/status", "api.example.com", "https://"])
def test_config_rejects_a_non_web_url(url: str) -> None:
    with pytest.raises(ValidationError):
        ExampleConfig(url=url)


def test_config_interval_has_a_minimum() -> None:
    assert ExampleConfig(interval_s=30).interval_s == 30
    with pytest.raises(ValidationError):
        ExampleConfig(interval_s=29)


def test_secrets_mask_the_token() -> None:
    secrets = ExampleSecrets(api_token=SecretStr("t" * 24))
    assert secrets.mask_values() == ["t" * 24]
    with pytest.raises(ValidationError):
        ExampleSecrets.model_validate({})
