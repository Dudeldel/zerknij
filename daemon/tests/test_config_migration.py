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
    return yaml.safe_load((FIXTURES / name).read_text(encoding="utf-8"))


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


def test_result_does_not_share_values_with_input() -> None:
    v1 = _load("config_v1_full.yaml")
    before = yaml.safe_dump(v1)
    v2 = migrate_config_1_to_2(v1)
    v2["google"]["accounts"]["work"]["email"] = "changed"
    v2["macros"]["items"].clear()
    v2["api"]["listen"] = "changed"
    assert yaml.safe_dump(v1) == before
    secrets = {"jira": {"a": 1}}
    out = migrate_secrets_1_to_2(secrets)
    out["atlassian"]["jira"]["a"] = 2
    assert secrets == {"jira": {"a": 1}}


@pytest.mark.parametrize("order", [("atlassian", "jira"), ("jira", "atlassian")])
def test_colliding_unknown_atlassian_key_is_merged_without_mutating_input(
    order: tuple[str, str],
) -> None:
    values = {"atlassian": {"x": 1}, "jira": {"site": "s"}}
    v1 = {k: values[k] for k in order}
    v2 = migrate_config_1_to_2(v1)
    assert v2["atlassian"] == {"x": 1, "jira": {"site": "s"}}
    assert v1 == {k: values[k] for k in order}
    assert values["atlassian"] == {"x": 1}


def test_null_v1_sections_are_skipped() -> None:
    raw = {"google": None, "jira": None, "macro_board": None, "standup": None, "calendar": None}
    assert migrate_config_1_to_2(raw) == {"version": 2}
    v2 = migrate_config_1_to_2({"jira": None, "bitbucket": {"workspace": "w"}})
    assert v2 == {"version": 2, "atlassian": {"bitbucket": {"workspace": "w"}}}


def test_null_v1_secrets_are_skipped() -> None:
    assert migrate_secrets_1_to_2({"jira": None, "bitbucket": None}) == {"version": 2}


def test_v1_secrets_merge_into_an_existing_atlassian_mapping() -> None:
    """No credential is lost; a moved key wins over the same key under `atlassian`."""
    raw = {
        "atlassian": {"jira": "stary", "inne": "X"},
        "jira": "J",
        "bitbucket": "B",
    }
    assert migrate_secrets_1_to_2(raw) == {
        "version": 2,
        "atlassian": {"jira": "J", "inne": "X", "bitbucket": "B"},
    }
    moved_first = {"bitbucket": "B", "atlassian": {"jira": "J"}}
    assert migrate_secrets_1_to_2(moved_first) == {
        "version": 2,
        "atlassian": {"jira": "J", "bitbucket": "B"},
    }


def test_v1_secrets_keep_a_non_mapping_atlassian_for_validation() -> None:
    assert migrate_secrets_1_to_2({"atlassian": "zle", "jira": "J"}) == {
        "version": 2,
        "atlassian": "zle",
    }
