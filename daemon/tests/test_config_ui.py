"""The `ui` section of the config (display, task 6)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from zerknij.config import CarouselConfig, Config, DisplayUsbConfig, UiConfig, load_config

REPO = Path(__file__).resolve().parent.parent


def test_ui_defaults_to_no_dir() -> None:
    assert UiConfig().dir is None
    assert Config().ui == UiConfig()


def test_dir_is_expanded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # `~` on Windows
    assert UiConfig(dir=Path("~/display/build-web")).dir == tmp_path / "display" / "build-web"


def test_relative_dir_is_rejected() -> None:
    with pytest.raises(ValidationError, match=r"ui\.dir"):
        UiConfig(dir=Path("display/build-web"))


def test_language_defaults_to_pl() -> None:
    assert UiConfig().language == "pl"
    assert Config().ui.language == "pl"
    assert Config.model_validate({"ui": {"language": "en"}}).ui.language == "en"


@pytest.mark.parametrize("value", ["de", "PL", "", None, 1])
def test_language_rejects_other_values(value: object) -> None:
    with pytest.raises(ValidationError, match="language"):
        Config.model_validate({"ui": {"language": value}})


def test_unknown_key_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Config.model_validate({"ui": {"dir": "/tmp/x", "port": 1}})


@pytest.mark.linux_only  # config.example.yaml has POSIX paths; its Windows examples come in W16
def test_example_config_sets_ui_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = load_config(REPO / "config.example.yaml")
    assert config.ui.dir == tmp_path / "Desktop" / "zerknij" / "display" / "build-web"


def test_display_usb_enabled_by_default_and_strict() -> None:
    assert Config().display_usb == DisplayUsbConfig(enabled=True)
    assert Config.model_validate({"display_usb": {"enabled": False}}).display_usb.enabled is False
    with pytest.raises(ValidationError):
        Config.model_validate({"display_usb": {"enabled": True, "port": "/dev/ttyACM0"}})


@pytest.mark.linux_only  # config.example.yaml has POSIX paths; its Windows examples come in W16
def test_example_config_enables_display_usb(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert load_config(REPO / "config.example.yaml").display_usb.enabled is True


def test_carousel_defaults_and_strict() -> None:
    assert Config().carousel == CarouselConfig(auto_advance=True, interval=15)
    config = Config.model_validate({"carousel": {"auto_advance": False, "interval": 60}})
    assert (config.carousel.auto_advance, config.carousel.interval) == (False, 60)
    with pytest.raises(ValidationError):
        Config.model_validate({"carousel": {"auto_advance": True, "speed": 3}})


@pytest.mark.parametrize("interval", [4, 601, 0, -1, 1.5])
def test_carousel_interval_bounds(interval: object) -> None:
    with pytest.raises(ValidationError, match="interval"):
        Config.model_validate({"carousel": {"interval": interval}})


@pytest.mark.parametrize("interval", [5, 600])
def test_carousel_interval_limits_pass(interval: int) -> None:
    assert Config.model_validate({"carousel": {"interval": interval}}).carousel.interval == interval
