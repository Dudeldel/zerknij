"""The `example` config section and secrets of the module template."""

import pytest
from pydantic import ValidationError

from tests.modules._template.test_source import TOKEN
from zerknij.modules._template.config import ExampleConfig
from zerknij.modules._template.secrets import ExampleSecrets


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
    secrets = ExampleSecrets(api_token=TOKEN)
    assert secrets.mask_values() == [TOKEN.get_secret_value()]
    with pytest.raises(ValidationError):
        ExampleSecrets.model_validate({})
