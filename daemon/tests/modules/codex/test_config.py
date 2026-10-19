"""The `codex` config section."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from zerknij.modules.codex.config import CodexConfig

COMMAND_MESSAGE = "codex_command musi być niepustym napisem albo listą niepustych napisów"


def test_defaults() -> None:
    config = CodexConfig()
    assert config.codex_command == ["codex"]
    assert config.codex_home is None
    assert config.usage_interval_s == 300


def test_command_as_a_string_becomes_a_one_element_list() -> None:
    assert CodexConfig.model_validate({"codex_command": "codex"}).codex_command == ["codex"]
    assert CodexConfig.model_validate({"codex_command": "/opt/bin/codex"}).codex_command == [
        "/opt/bin/codex"
    ]


def test_command_as_a_list_is_an_argv_prefix() -> None:
    command = ["/home/user/.nvm/bin/node", "/home/user/.nvm/bin/codex"]
    assert CodexConfig.model_validate({"codex_command": command}).codex_command == command


@pytest.mark.parametrize("value", ["", [], [""], ["node", ""]])
def test_empty_command_is_rejected_with_the_polish_message(value: object) -> None:
    with pytest.raises(ValidationError) as info:
        CodexConfig.model_validate({"codex_command": value})
    assert COMMAND_MESSAGE in str(info.value)


@pytest.mark.parametrize("value", [None, 3, ["codex", 3]])
def test_command_of_a_wrong_type_is_rejected(value: object) -> None:
    with pytest.raises(ValidationError):
        CodexConfig.model_validate({"codex_command": value})


def test_usage_interval_has_a_minimum_of_60() -> None:
    assert CodexConfig(usage_interval_s=60).usage_interval_s == 60
    with pytest.raises(ValidationError):
        CodexConfig(usage_interval_s=59)


def test_home_defaults_to_codex_home_variable(tmp_path: Path) -> None:
    # The conftest points `CODEX_HOME` at `tmp_path / "codex"`.
    assert CodexConfig().home() == tmp_path / "codex"


def test_home_without_variable_is_dot_codex(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("CODEX_HOME")
    assert CodexConfig().home() == tmp_path / "home" / ".codex"


def test_configured_home_wins_and_is_expanded(tmp_path: Path) -> None:
    config = CodexConfig.model_validate({"codex_home": "~/inny-codex"})
    assert config.codex_home == tmp_path / "home" / "inny-codex"
    assert config.home() == tmp_path / "home" / "inny-codex"
