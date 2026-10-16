"""Config v2: core keys at the top level, every other key a section owned by a module id."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import BaseModel

from tests.helpers.sample_modules import sample_module
from zerknij.config import (
    UNMIGRATED_SECTIONS,
    Config,
    ConfigError,
    config_from_raw,
    known_sections,
    load_config,
)
from zerknij.config_migration import migrate_config_1_to_2
from zerknij.core.model import Strict
from zerknij.core.sections import SectionSpec
from zerknij.modules.atlassian import ATLASSIAN_SECTION
from zerknij.modules.atlassian.config import AtlassianSection, BranchConfig
from zerknij.modules.browser.config import BROWSER_SECTION
from zerknij.modules.claude.config import CLAUDE_SECTION, ClaudeConfig
from zerknij.modules.discord.config import DISCORD_SECTION
from zerknij.modules.google import GOOGLE_SECTION
from zerknij.modules.google.config import GoogleSection
from zerknij.modules.macros.config import MACROS_SECTION, MacrosSection
from zerknij.modules.mail.config import MAIL_SECTION
from zerknij.modules.media.config import MEDIA_SECTION, MediaConfig
from zerknij.modules.mic.config import MIC_SECTION, MicConfig
from zerknij.modules.system.config import SYSTEM_SECTION, SystemConfig
from zerknij.modules.weather.config import WEATHER_SECTION

FIXTURES = Path(__file__).parent / "fixtures"

V2_TEXT = """\
version: 2
api: {listen: "127.0.0.1:9999"}
logging: {level: DEBUG}
weather: {latitude: 52.2, longitude: 21.0}
atlassian:
  jira: {site: "https://demo.atlassian.net", statuses: [Draft, ToDev]}
  bitbucket: {workspace: demo, repos: [app]}
  dev_repo: ~/repo
  branch: {ticket_regex: '^([A-Z]+-\\d+)'}
google:
  accounts:
    work: {email: jan@example.com}
  calendar: {account: work, remind_minutes: [10]}
  chat: {account: work}
  tasks: {account: work, lists: [Moje]}
claude: {usage_interval_s: 300}
browser: {chrome_command: [chromium]}
mail:
  accounts: [{email: a@example.com, label: A, webmail: gmail}]
media: {player: vlc}
mic: {}
system: {}
discord: {command: [discord-ptb]}
macros:
  items:
    - {id: m, label: M, steps: [{wait: {seconds: 1}}]}
  board: {favorites: [m, standup]}
  standup: {repos: [/tmp/repo], author_email: jan@example.com}
"""


def raw(text: str) -> dict[str, Any]:
    data = yaml.safe_load(text)
    assert isinstance(data, dict)
    return data


def error(text: str, **kwargs: Any) -> str:
    with pytest.raises(ConfigError) as info:
        config_from_raw(raw(text), source="cfg.yaml", **kwargs)
    return str(info.value)


def test_v2_with_every_section_loads() -> None:
    config = config_from_raw(raw(V2_TEXT), source="cfg.yaml")
    assert config.version == 2
    assert config.api.listen == "127.0.0.1:9999"
    assert config.logging.level == "DEBUG"
    weather = config.section(WEATHER_SECTION)
    assert weather is not None and weather.latitude == 52.2
    atlassian = config.section(ATLASSIAN_SECTION)
    assert isinstance(atlassian, AtlassianSection)
    assert atlassian.jira is not None and atlassian.jira.site == "https://demo.atlassian.net"
    assert atlassian.bitbucket is not None and atlassian.bitbucket.repos == ["app"]
    assert atlassian.dev_repo == Path.home() / "repo"
    assert atlassian.branch == BranchConfig(ticket_regex=r"^([A-Z]+-\d+)")
    google = config.section(GOOGLE_SECTION)
    assert isinstance(google, GoogleSection)
    assert google.accounts["work"].email == "jan@example.com"
    assert google.calendar is not None and google.calendar.remind_minutes == [10]
    assert google.chat is not None and google.chat.account == "work"
    assert google.tasks is not None and google.tasks.lists == ["Moje"]
    claude = config.section(CLAUDE_SECTION)
    assert claude is not None and claude.usage_interval_s == 300
    browser = config.section(BROWSER_SECTION)
    assert browser is not None and browser.chrome_command == ["chromium"]
    mail = config.section(MAIL_SECTION)
    assert mail is not None and mail.accounts[0].label == "A"
    assert config.section(MEDIA_SECTION) == MediaConfig(player="vlc")
    assert config.section(MIC_SECTION) == MicConfig()
    assert config.section(SYSTEM_SECTION) == SystemConfig()
    discord = config.section(DISCORD_SECTION)
    assert discord is not None and discord.command == ["discord-ptb"]
    macros = config.section(MACROS_SECTION)
    assert isinstance(macros, MacrosSection)
    assert [item.id for item in macros.items] == ["m"]
    assert macros.board is not None and macros.board.favorites == ["m", "standup"]
    assert macros.standup is not None and macros.standup.author_email == "jan@example.com"


def test_v1_full_fixture_and_its_migration_load_equal() -> None:
    v1 = raw((FIXTURES / "config_v1_full.yaml").read_text(encoding="utf-8"))
    from_v1 = config_from_raw(v1, source="v1.yaml")
    from_v2 = config_from_raw(migrate_config_1_to_2(v1), source="v2.yaml")
    assert from_v1 == from_v2
    atlassian = from_v1.section(ATLASSIAN_SECTION)
    assert atlassian is not None and atlassian.jira is not None
    assert atlassian.jira.site == v1["jira"]["site"]


def test_load_config_migrates_v1_in_memory_and_never_writes(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    text = (FIXTURES / "config_v1_minimal.yaml").read_text(encoding="utf-8")
    path.write_text(text, encoding="utf-8")
    config = load_config(path)
    assert config.version == 2
    weather = config.section(WEATHER_SECTION)
    assert weather is not None and weather.latitude == 52.2297
    assert path.read_text(encoding="utf-8") == text


def test_absent_sections_default_enabled_or_none() -> None:
    config = config_from_raw({}, source="cfg.yaml")
    assert config.section(CLAUDE_SECTION) == ClaudeConfig()
    assert config.section(MACROS_SECTION) == MacrosSection()
    assert config.section(MEDIA_SECTION) == MediaConfig()
    assert config.section(MIC_SECTION) == MicConfig()
    assert config.section(SYSTEM_SECTION) == SystemConfig()
    assert config.section(WEATHER_SECTION) is None
    assert config.section(ATLASSIAN_SECTION) is None
    assert config.section(GOOGLE_SECTION) is None


V1_SECTION_NAMES = (
    "weather",
    "jira",
    "bitbucket",
    "dev_repo",
    "branch",
    "google",
    "calendar",
    "chat",
    "tasks",
    "claude",
    "browser",
    "mail",
    "media",
    "discord",
    "macros",
    "macro_board",
    "standup",
)


@pytest.mark.parametrize("name", V1_SECTION_NAMES)
def test_config_has_no_v1_section_attributes(name: str) -> None:
    # Sections are read only through `Config.section`.
    assert not hasattr(Config, name)
    assert not hasattr(Config(), name)


def test_known_sections_add_the_builtin_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    module = sample_module("sample")
    monkeypatch.setattr("zerknij.config.BUILTIN_MODULES", (module,))
    assert known_sections() == (*UNMIGRATED_SECTIONS, module.section)


def test_known_sections_are_the_unmigrated_ones_then_the_modules() -> None:
    assert known_sections() == (
        *UNMIGRATED_SECTIONS,
        WEATHER_SECTION,
        BROWSER_SECTION,
        ATLASSIAN_SECTION,
        GOOGLE_SECTION,
        CLAUDE_SECTION,
        MAIL_SECTION,
        MEDIA_SECTION,
        MIC_SECTION,
        SYSTEM_SECTION,
        DISCORD_SECTION,
        MACROS_SECTION,
    )
    # The macros were the last unmigrated section; F1 removes the transition.
    assert UNMIGRATED_SECTIONS == ()
    assert MACROS_SECTION.default_enabled is True


def test_unknown_top_level_key() -> None:
    message = error("version: 2\nfoo: 1\n")
    assert message.startswith("cfg.yaml: błędy konfiguracji:\n")
    assert "  - foo: nieznany klucz" in message


def test_sections_is_not_a_yaml_key() -> None:
    assert "  - sections: nieznany klucz" in error("sections: {}\n")


def test_unsupported_version() -> None:
    message = error("version: 3\n")
    assert message == "cfg.yaml: nieobsługiwana wersja konfiguracji 3 (obsługiwana: 2)"


def test_non_integer_version_names_the_source() -> None:
    assert error("version: x\n").startswith("cfg.yaml: ")


def test_section_error_is_located_under_its_id() -> None:
    message = error(
        'version: 2\natlassian:\n  jira: {site: "http://demo.atlassian.net", statuses: [A]}\n'
    )
    assert "  - atlassian.jira.site: " in message


def test_errors_from_core_and_sections_are_collected() -> None:
    message = error("api: {max_items: 0}\nweather: {latitude: 100, longitude: 0}\nfoo: 1\n")
    assert "  - api.max_items: " in message
    assert "  - weather.latitude: " in message
    assert "  - foo: nieznany klucz" in message


def test_v1_input_errors_use_v2_locations() -> None:
    message = error('jira: {site: "http://demo.atlassian.net", statuses: [A]}\n')
    assert "  - atlassian.jira.site: " in message


def test_google_account_check_is_located_under_google() -> None:
    text = (
        "version: 2\n"
        "google:\n  accounts:\n    work: {email: a@example.com}\n  calendar: {account: private}\n"
    )
    assert "  - google.calendar.account: konto private nie ma wpisu w google.accounts" in error(
        text
    )


def test_macro_unique_ids_located_at_items() -> None:
    step = "steps: [{wait: {seconds: 1}}]"
    text = (
        "version: 2\n"
        f"macros:\n  items:\n    - {{id: a, label: A, {step}}}\n    - {{id: a, label: B, {step}}}\n"
    )
    assert "  - macros.items: id makra a powtarza się" in error(text)


def test_macro_unknown_favorite_located_at_board_favorites() -> None:
    text = "version: 2\nmacros:\n  board: {favorites: [standup, nie-ma]}\n"
    assert "  - macros.board.favorites: nieznane makro nie-ma" in error(text)


def test_dev_repo_is_expanded_in_atlassian() -> None:
    config = config_from_raw({"atlassian": {"dev_repo": "~/repo"}}, source="cfg.yaml")
    atlassian = config.section(ATLASSIAN_SECTION)
    assert atlassian is not None and atlassian.dev_repo == Path.home() / "repo"


class _Extra(Strict):
    level: int = 1


_EXTRA_SECTION: SectionSpec[_Extra, Any] = SectionSpec(id="extra", model=_Extra)


def test_sections_outside_the_registry_can_be_passed() -> None:
    config = config_from_raw({"extra": {"level": 3}}, source="t", sections=[_EXTRA_SECTION])
    assert config.section(_EXTRA_SECTION) == _Extra(level=3)
    assert "  - extra.level: " in error("extra: {level: x}\n", sections=[_EXTRA_SECTION])
    assert "  - weather: nieznany klucz" in error(
        "weather: {latitude: 1, longitude: 1}\n", sections=[_EXTRA_SECTION]
    )


def test_section_with_a_foreign_model_is_a_type_error() -> None:
    config = Config(sections={"weather": _Extra()})
    with pytest.raises(TypeError):
        config.section(WEATHER_SECTION)


def test_null_optional_section_is_absent() -> None:
    config = config_from_raw({"weather": None}, source="cfg.yaml")
    assert config.section(WEATHER_SECTION) is None


def test_sections_hold_models() -> None:
    config = config_from_raw(raw(V2_TEXT), source="cfg.yaml")
    assert all(isinstance(model, BaseModel) for model in config.sections.values())
    assert set(config.sections) == {spec.id for spec in known_sections()}


def test_null_v1_google_is_absent() -> None:
    config = config_from_raw({"google": None}, source="cfg.yaml")
    assert config.section(GOOGLE_SECTION) is None


def test_null_v1_jira_creates_no_atlassian_section() -> None:
    config = config_from_raw({"jira": None}, source="cfg.yaml")
    assert config.section(ATLASSIAN_SECTION) is None
    assert "atlassian" not in config.sections


def test_v1_calendar_without_google_still_fails_the_account_check() -> None:
    message = error("calendar: {account: work}\n")
    assert "  - google.calendar.account: konto work nie ma wpisu w google.accounts" in message


def test_empty_google_section_needs_accounts() -> None:
    assert error("google: {}\n").endswith("\n  - google.accounts: Field required")
    assert error("version: 2\ngoogle: {}\n").endswith("\n  - google.accounts: Field required")


class _Required(Strict):
    level: int


_ON_SECTION: SectionSpec[_Extra, Any] = SectionSpec(
    id="on_by_default", model=_Extra, default_enabled=True
)
_OPTIONAL_SECTION: SectionSpec[_Required, Any] = SectionSpec(id="optional", model=_Required)
_SWITCHABLE = [_ON_SECTION, _OPTIONAL_SECTION]


@pytest.mark.parametrize("spec", _SWITCHABLE, ids=lambda spec: spec.id)
def test_enabled_false_switches_a_section_off(spec: SectionSpec[Any, Any]) -> None:
    config = config_from_raw(
        {"version": 2, spec.id: {"enabled": False}}, source="cfg.yaml", sections=_SWITCHABLE
    )
    assert config.switched_off == frozenset({spec.id})
    assert config.section(spec) is None
    assert spec.id not in config.sections


def test_switched_off_section_keeps_its_settings_unvalidated() -> None:
    text = (
        "version: 2\noptional: {enabled: false, level: x}\non_by_default: {enabled: false, x: 1}\n"
    )
    config = config_from_raw(raw(text), source="cfg.yaml", sections=_SWITCHABLE)
    assert config.switched_off == frozenset({"optional", "on_by_default"})
    assert config.section(_OPTIONAL_SECTION) is None
    assert config.section(_ON_SECTION) is None


def test_enabled_false_is_rejected_for_unmigrated_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    # No section is unmigrated any more (`UNMIGRATED_SECTIONS == ()`); the rejection stays until
    # F1 removes it, so it is checked on a section marked unmigrated for the test.
    monkeypatch.setattr("zerknij.config._UNMIGRATED_IDS", frozenset({"weather"}))
    text = "version: 2\nweather: {enabled: false, latitude: 52.2, longitude: 21.0}\n"
    assert "  - weather.enabled: wyłączanie tej sekcji jeszcze nieobsługiwane" in error(text)


@pytest.mark.parametrize(
    "text",
    ["version: 2\nmacros: {enabled: false}\n", "version: 2\nmacros: {enabled: false, items: []}\n"],
    ids=["macros", "macros-with-settings"],
)
def test_migrated_macros_can_be_switched_off(text: str) -> None:
    config = config_from_raw(raw(text), source="cfg.yaml")
    assert config.switched_off == frozenset({"macros"})
    assert config.section(MACROS_SECTION) is None


def test_migrated_weather_can_be_switched_off() -> None:
    text = "version: 2\nweather: {enabled: false, latitude: 52.2, longitude: 21.0}\n"
    config = config_from_raw(raw(text), source="cfg.yaml")
    assert config.switched_off == frozenset({"weather"})
    assert config.section(WEATHER_SECTION) is None


def test_enabled_true_is_a_no_op() -> None:
    text = "version: 2\nweather: {enabled: true, latitude: 52.2, longitude: 21.0}\n"
    config = config_from_raw(raw(text), source="cfg.yaml")
    plain = config_from_raw(
        raw("version: 2\nweather: {latitude: 52.2, longitude: 21.0}\n"), source="cfg.yaml"
    )
    assert config == plain
    assert config.switched_off == frozenset()
    assert (
        config_from_raw({"claude": {"enabled": True}}, source="t").section(CLAUDE_SECTION)
        == ClaudeConfig()
    )


@pytest.mark.parametrize("value", ["no", 0, 1, "false", None, [False]])
def test_non_boolean_enabled_is_an_error_at_its_location(value: object) -> None:
    with pytest.raises(ConfigError) as info:
        config_from_raw({"version": 2, "media": {"enabled": value}}, source="cfg.yaml")
    assert "\n  - media.enabled: " in str(info.value)


def test_enabled_error_is_collected_with_the_section_errors() -> None:
    message = error("version: 2\nweather: {enabled: x, latitude: 100, longitude: 0}\n")
    assert "  - weather.enabled: " in message
    assert "  - weather.latitude: " in message


def test_enabled_switch_works_for_sections_passed_explicitly() -> None:
    config = config_from_raw(
        {"extra": {"enabled": False, "level": "x"}}, source="t", sections=[_EXTRA_SECTION]
    )
    assert config.switched_off == frozenset({"extra"})
    assert config.section(_EXTRA_SECTION) is None


def test_v1_migration_adds_no_enabled_key() -> None:
    v1 = raw((FIXTURES / "config_v1_full.yaml").read_text(encoding="utf-8"))
    migrated = migrate_config_1_to_2(v1)
    section_ids = {MACROS_SECTION.id, MAIL_SECTION.id}
    sections = {key: value for key, value in migrated.items() if key in section_ids}
    assert sections and all("enabled" not in value for value in sections.values())
    assert config_from_raw(v1, source="v1.yaml").switched_off == frozenset()


def test_switched_off_is_not_a_yaml_key() -> None:
    assert "  - switched_off: nieznany klucz" in error("switched_off: [weather]\n")
