"""The `discord` section of the config (the "Discord on the display" stage)."""

from pathlib import Path

import pytest

from zerknij.config import Config, ConfigError, load_config

REPO = Path(__file__).parents[1]
MESSAGE = "discord.command musi być niepustą listą niepustych napisów bez znaku NUL"


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_without_section_discord_is_none(tmp_path: Path) -> None:
    assert Config().discord is None
    assert load_config(write(tmp_path, "")).discord is None


def test_empty_section_gives_default_command(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "discord: {}\n"))
    assert config.discord is not None
    assert config.discord.command == ["discord"]


@pytest.mark.parametrize("command", ["[]", '[""]', '["dis\\u0000cord"]'])
def test_invalid_command_is_rejected(tmp_path: Path, command: str) -> None:
    with pytest.raises(ConfigError, match=MESSAGE):
        load_config(write(tmp_path, f"discord:\n  command: {command}\n"))


def test_unknown_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"discord\.cmd"):
        load_config(write(tmp_path, "discord: {cmd: [x]}\n"))


def test_example_config_has_discord_section() -> None:
    config = load_config(REPO / "config.example.yaml")
    assert config.discord is not None
    assert config.discord.command == ["discord"]
