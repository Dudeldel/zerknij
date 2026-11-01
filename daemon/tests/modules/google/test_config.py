"""The `google` section through the config loader (v1 layout, migrated in memory)."""

from pathlib import Path

import pytest

from tests.test_config import REPO, write
from zerknij.config import ConfigError, load_config
from zerknij.modules.google.config import GOOGLE_SECTION


@pytest.mark.linux_only  # config.example.yaml has POSIX paths; its Windows examples come in W16
def test_example_config_has_google_sections_on_work_account() -> None:
    config = load_config(REPO / "config.example.yaml")
    google = config.section(GOOGLE_SECTION)
    assert google is not None
    assert list(google.accounts) == ["work"]
    assert google.calendar is not None and google.calendar.account == "work"
    assert google.calendar.remind_minutes == [5, 1]
    assert google.chat is not None and google.chat.account == "work"
    assert google.chat.url_space == "https://chat.google.com/app/chat/{id}"
    assert google.tasks is not None
    assert (google.tasks.account, google.tasks.lists, google.tasks.interval_s) == (
        "work",
        "all",
        300,
    )


GOOGLE_SECTIONS = """\
google:
  accounts:
    work: {email: jan.kowalski@example.com}
    private: {email: jan@example.org}
calendar:
  account: work
  remind_minutes: [5, 1]
chat:
  account: work
  interval_s: 60
  lookback_days: 7
  url_space: "https://chat.google.com/app/chat/{id}"
  url_dm: "https://chat.google.com/app/chat/{id}"
tasks:
  account: private
  lists: all
  interval_s: 300
"""

GOOGLE_BOTH = (
    "google:\n  accounts:\n    work: {email: a@example.com}\n    private: {email: b@example.com}\n"
)


def test_google_sections_from_spec(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, GOOGLE_SECTIONS))
    google = config.section(GOOGLE_SECTION)
    assert google is not None
    assert google.accounts["work"].email == "jan.kowalski@example.com"
    assert google.accounts["private"].email == "jan@example.org"
    assert google.calendar is not None and google.calendar.remind_minutes == [5, 1]
    assert google.chat is not None and google.chat.url_dm == "https://chat.google.com/app/chat/{id}"
    assert google.tasks is not None and google.tasks.lists == "all"


def test_google_sections_defaults(tmp_path: Path) -> None:
    text = GOOGLE_BOTH + "calendar: {}\nchat: {}\ntasks: {}\n"
    config = load_config(write(tmp_path, text))
    google = config.section(GOOGLE_SECTION)
    assert google.calendar is not None and google.chat is not None and google.tasks is not None
    assert (google.calendar.account, google.calendar.remind_minutes) == ("work", [5, 1])
    assert google.chat.account == "work"
    assert google.chat.interval_s == 60
    assert google.chat.lookback_days == 7
    assert google.chat.url_space == "https://chat.google.com/app/chat/{id}"
    assert google.chat.url_dm == "https://chat.google.com/app/chat/{id}"
    assert (google.tasks.account, google.tasks.lists, google.tasks.interval_s) == (
        "private",
        "all",
        300,
    )


def test_google_sections_absent_by_default(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, ""))
    assert config.section(GOOGLE_SECTION) is None


def test_chat_without_google_section_names_the_key(tmp_path: Path) -> None:
    with pytest.raises(
        ConfigError, match=r"chat\.account: konto work nie ma wpisu w google\.accounts"
    ):
        load_config(write(tmp_path, "chat: {}\n"))


def test_tasks_private_without_private_account(tmp_path: Path) -> None:
    text = "google:\n  accounts:\n    work: {email: a@example.com}\ntasks:\n  account: private\n"
    with pytest.raises(ConfigError, match=r"tasks\.account: konto private"):
        load_config(write(tmp_path, text))


def test_calendar_on_private_account(tmp_path: Path) -> None:
    text = (
        "google:\n  accounts:\n    private: {email: b@example.com}\ncalendar:\n  account: private\n"
    )
    config = load_config(write(tmp_path, text))
    google = config.section(GOOGLE_SECTION)
    assert google.calendar is not None and google.calendar.account == "private"


@pytest.mark.parametrize("value", ["[5, 5]", "[0]", "[1441]", "[-1]", "[1.5]"])
def test_invalid_remind_minutes(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError, match=r"calendar\.remind_minutes"):
        load_config(write(tmp_path, GOOGLE_BOTH + f"calendar:\n  remind_minutes: {value}\n"))


def test_empty_remind_minutes_is_ok(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, GOOGLE_BOTH + "calendar:\n  remind_minutes: []\n"))
    google = config.section(GOOGLE_SECTION)
    assert google.calendar is not None and google.calendar.remind_minutes == []


@pytest.mark.parametrize("key", ["url_dm", "url_space"])
@pytest.mark.parametrize("value", ["http://x/{id}", "https://x/", "https://x/{id}/{id}"])
def test_invalid_chat_urls(tmp_path: Path, key: str, value: str) -> None:
    with pytest.raises(ConfigError, match=rf"chat\.{key}"):
        load_config(write(tmp_path, GOOGLE_BOTH + f'chat:\n  {key}: "{value}"\n'))


@pytest.mark.parametrize(
    ("key", "value"),
    [("interval_s", "29"), ("lookback_days", "0"), ("lookback_days", "31")],
)
def test_chat_limits(tmp_path: Path, key: str, value: str) -> None:
    with pytest.raises(ConfigError, match=rf"chat\.{key}"):
        load_config(write(tmp_path, GOOGLE_BOTH + f"chat:\n  {key}: {value}\n"))


def test_tasks_interval_minimum(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"tasks\.interval_s"):
        load_config(write(tmp_path, GOOGLE_BOTH + "tasks:\n  interval_s: 59\n"))


@pytest.mark.parametrize("value", ["[]", "['']", "[Praca, '']", "Praca"])
def test_invalid_task_lists(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError, match=r"tasks\.lists"):
        load_config(write(tmp_path, GOOGLE_BOTH + f"tasks:\n  lists: {value}\n"))


def test_task_lists_by_title(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, GOOGLE_BOTH + "tasks:\n  lists: [Praca, Dom]\n"))
    google = config.section(GOOGLE_SECTION)
    assert google.tasks is not None and google.tasks.lists == ["Praca", "Dom"]


@pytest.mark.parametrize("email", ["bez-małpy", "", "a@b@c", "a b@example.com", "@example.com"])
def test_invalid_google_email(tmp_path: Path, email: str) -> None:
    text = f'google:\n  accounts:\n    work: {{email: "{email}"}}\n'
    with pytest.raises(ConfigError, match=r"google\.accounts\.work\.email"):
        load_config(write(tmp_path, text))


def test_google_needs_at_least_one_account(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"google\.accounts"):
        load_config(write(tmp_path, "google:\n  accounts: {}\n"))


def test_google_account_names_are_fixed(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"google\.accounts"):
        load_config(write(tmp_path, "google:\n  accounts:\n    other: {email: a@example.com}\n"))


@pytest.mark.parametrize("section", ["calendar", "chat", "tasks"])
def test_unknown_key_in_topic_sections(tmp_path: Path, section: str) -> None:
    with pytest.raises(ConfigError, match=rf"{section}\.colour"):
        load_config(write(tmp_path, GOOGLE_BOTH + f"{section}:\n  colour: 1\n"))


def test_unknown_key_in_google_section(tmp_path: Path) -> None:
    text = "google:\n  colour: 1\n  accounts:\n    work: {email: a@example.com}\n"
    with pytest.raises(ConfigError, match=r"google\.colour"):
        load_config(write(tmp_path, text))
    text = "google:\n  accounts:\n    work: {email: a@example.com, name: x}\n"
    with pytest.raises(ConfigError, match=r"google\.accounts\.work\.name"):
        load_config(write(tmp_path, text))


def test_each_missing_account_is_located_at_its_field(tmp_path: Path) -> None:
    text = (
        "version: 2\ngoogle:\n  accounts:\n    work: {email: a@example.com}\n"
        "  calendar: {account: private}\n  tasks: {}\n"
    )
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, text))
    lines = str(info.value).splitlines()[1:]
    assert lines == [
        "  - google.calendar.account: konto private nie ma wpisu w google.accounts",
        "  - google.tasks.account: konto private nie ma wpisu w google.accounts",
    ]
