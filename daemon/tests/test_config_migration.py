from pathlib import Path

import pytest
import yaml

from zerknij.config import ConfigError
from zerknij.config_migration import (
    CONFIG_VERSION,
    config_version,
    migrate_config_1_to_2,
    migrate_secrets_1_to_2,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return yaml.safe_load((FIXTURES / name).read_text())


def test_full_fixture_keys_land_at_their_v2_place() -> None:
    v1 = _load("config_v1_full.yaml")
    v2 = migrate_config_1_to_2(v1)
    assert CONFIG_VERSION == 2
    assert next(iter(v2)) == "version" and v2["version"] == 2
    assert v2["atlassian"]["jira"] == v1["jira"]
    assert v2["atlassian"]["jira"]["site"] == v1["jira"]["site"]
    assert v2["atlassian"]["bitbucket"] == v1["bitbucket"]
    assert v2["atlassian"]["dev_repo"] == v1["dev_repo"] == "/home/user/work/app"
    assert v2["atlassian"]["branch"] == v1["branch"]
    assert v2["google"]["accounts"] == v1["google"]["accounts"]
    assert v2["google"]["accounts"]["work"]["email"] == "jan.kowalski@example.com"
    assert v2["google"]["calendar"] == v1["calendar"]
    assert v2["google"]["chat"] == v1["chat"]
    assert v2["google"]["tasks"] == v1["tasks"]
    assert v2["macros"]["items"] == v1["macros"]
    assert v2["macros"]["items"][0]["id"] == "startup"
    assert v2["macros"]["board"]["favorites"] == ["startup", "lock", "standup"]
    assert v2["macros"]["standup"] == v1["standup"]
    assert v2["macros"]["standup"]["from_status"] == "In Dev"
    for key in (
        "api",
        "privacy",
        "logging",
        "ui",
        "display_usb",
        "weather",
        "browser",
        "media",
        "discord",
        "claude",
        "mail",
    ):
        assert v2[key] == v1[key]
    for key in (
        "jira",
        "bitbucket",
        "dev_repo",
        "branch",
        "calendar",
        "chat",
        "tasks",
        "macro_board",
        "standup",
    ):
        assert key not in v2


def test_input_is_not_mutated() -> None:
    v1 = _load("config_v1_full.yaml")
    before = yaml.safe_dump(v1)
    migrate_config_1_to_2(v1)
    assert yaml.safe_dump(v1) == before


def test_minimal_fixture_creates_no_empty_sections() -> None:
    v1 = _load("config_v1_minimal.yaml")
    assert migrate_config_1_to_2(v1) == {"version": 2, "api": v1["api"], "weather": v1["weather"]}


def test_unknown_key_stays_at_top_level() -> None:
    v2 = migrate_config_1_to_2({"foo": 1, "jira": {"site": "x"}})
    assert v2 == {"version": 2, "foo": 1, "atlassian": {"jira": {"site": "x"}}}


def test_secrets_move_under_atlassian() -> None:
    assert migrate_secrets_1_to_2({"jira": "A", "bitbucket": "B"}) == {
        "version": 2,
        "atlassian": {"jira": "A", "bitbucket": "B"},
    }
    assert migrate_secrets_1_to_2({}) == {"version": 2}


def test_config_version() -> None:
    assert config_version({}) == 1
    assert config_version({"version": 2}) == 2
    with pytest.raises(ConfigError):
        config_version({"version": "x"})
