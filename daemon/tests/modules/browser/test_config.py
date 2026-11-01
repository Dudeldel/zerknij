"""The `browser` section: `watch` patterns, `unread_regex` and `meet` (M4, spec §13)."""

from pathlib import Path

import pytest

from zerknij.config import ConfigError, load_config
from zerknij.modules.browser.config import BROWSER_SECTION, MeetConfig

REPO = Path(__file__).parents[3]


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_browser_defaults(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, ""))
    browser = config.section(BROWSER_SECTION)
    assert browser.watch.messenger == ["https://www.facebook.com/messages/*"]
    assert browser.watch.whatsapp == ["https://web.whatsapp.com/*"]
    assert browser.meet == MeetConfig(microphone=False, camera=False)
    assert browser.unread_pattern.search("(3) Messenger").group(1) == "3"  # type: ignore[union-attr]


def test_empty_watch_lists_are_allowed(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "browser:\n  watch:\n    messenger: []\n"))
    browser = config.section(BROWSER_SECTION)
    assert browser.watch.messenger == []
    assert browser.watch.whatsapp == ["https://web.whatsapp.com/*"]


def test_meet_partial_override(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "browser:\n  meet: {microphone: true}\n"))
    browser = config.section(BROWSER_SECTION)
    assert browser.meet == MeetConfig(microphone=True, camera=False)


def test_invalid_watch_pattern_names_the_field(tmp_path: Path) -> None:
    text = 'browser:\n  watch:\n    messenger: ["http://www.messenger.com/*"]\n'
    with pytest.raises(ConfigError, match=r"browser\.watch\.messenger\.0"):
        load_config(write(tmp_path, text))


def test_unknown_watch_key_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"browser\.watch"):
        load_config(write(tmp_path, "browser:\n  watch:\n    telegram: []\n"))


def test_invalid_unread_regex_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="niepoprawne wyrażenie regularne"):
        load_config(write(tmp_path, 'browser:\n  unread_regex: "("\n'))


def test_unread_regex_without_group_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="wyrażenie musi mieć grupę"):
        load_config(write(tmp_path, "browser:\n  unread_regex: '\\d+'\n"))


@pytest.mark.linux_only  # config.example.yaml has POSIX paths; its Windows examples come in W16
def test_example_config_still_loads() -> None:
    config = load_config(REPO / "config.example.yaml")
    browser = config.section(BROWSER_SECTION)
    assert browser.watch.messenger == ["https://www.facebook.com/messages/*"]
    assert browser.watch.whatsapp == ["https://web.whatsapp.com/*"]
    assert browser.meet == MeetConfig(microphone=False, camera=False)


def test_missing_command_uses_platform_browser(tmp_path: Path) -> None:
    # The section leaves the command to the platform launcher (`AppLauncher.browser_command`).
    browser = load_config(write(tmp_path, "")).section(BROWSER_SECTION)
    assert browser.chrome_command is None
    assert BROWSER_SECTION.model().chrome_command is None


def test_explicit_command_wins(tmp_path: Path) -> None:
    text = "browser:\n  chrome_command: [/opt/chrome/chrome, --profile-directory=Work]\n"
    browser = load_config(write(tmp_path, text)).section(BROWSER_SECTION)
    assert browser.chrome_command == ["/opt/chrome/chrome", "--profile-directory=Work"]
