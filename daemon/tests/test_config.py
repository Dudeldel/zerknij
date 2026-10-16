from pathlib import Path

import pytest
import yaml

from zerknij.config import (
    CLAUDE_SECTION,
    GOOGLE_SECTION,
    ApiConfig,
    ConfigError,
    config_from_raw,
    load_config,
)
from zerknij.config_migration import migrate_config_1_to_2
from zerknij.modules.browser.config import BROWSER_SECTION
from zerknij.modules.weather.config import WEATHER_SECTION

EXAMPLE_CCUSAGE = [
    "/home/user/.nvm/versions/node/v20.20.2/bin/node",
    "/home/user/.nvm/versions/node/v20.20.2/bin/ccusage",
]

REPO = Path(__file__).parents[1]


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_empty_file_gives_defaults(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, ""))
    weather = config.section(WEATHER_SECTION)
    browser = config.section(BROWSER_SECTION)
    assert config.api.listen == "127.0.0.1:8765"
    assert config.api.host == "127.0.0.1"
    assert config.api.port == 8765
    assert config.privacy.show_counts is True
    assert config.logging.level == "INFO"
    assert weather is None
    assert browser.chrome_command == ["google-chrome"]


def test_weather_section(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "weather:\n  latitude: 52.2\n  longitude: 21.0\n"))
    weather = config.section(WEATHER_SECTION)
    assert weather is not None
    assert weather.interval_s == 900


def test_browser_chrome_command(tmp_path: Path) -> None:
    text = "browser:\n  chrome_command: [/opt/chrome/chrome, --profile-directory=Work]\n"
    config = load_config(write(tmp_path, text))
    browser = config.section(BROWSER_SECTION)
    assert browser.chrome_command == ["/opt/chrome/chrome", "--profile-directory=Work"]


@pytest.mark.parametrize("value", ["[]", "['']", "[google-chrome, '']", "''", "google-chrome"])
def test_invalid_chrome_command_is_rejected(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError, match=r"browser\.chrome_command") as excinfo:
        load_config(write(tmp_path, f"browser:\n  chrome_command: {value}\n"))
    assert "Value error" not in str(excinfo.value)


def test_empty_chrome_command_message_is_readable(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="niepustą listą niepustych napisów"):
        load_config(write(tmp_path, "browser:\n  chrome_command: []\n"))


def test_unknown_browser_key_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"browser\.profile"):
        load_config(write(tmp_path, "browser:\n  profile: foo\n"))


def test_unknown_key_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="wether"):
        load_config(write(tmp_path, "wether: {}\n"))


def test_invalid_value_names_the_field(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"weather\.latitude"):
        load_config(write(tmp_path, "weather:\n  latitude: 200\n  longitude: 21.0\n"))


def test_lan_listen_requires_allow_lan(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="allow_lan"):
        load_config(write(tmp_path, "api:\n  listen: 192.168.1.5:8765\n"))


def test_lan_listen_with_allow_lan(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "api:\n  listen: 0.0.0.0:8765\n  allow_lan: true\n"))
    assert config.api.client_url == "http://127.0.0.1:8765"


@pytest.mark.parametrize("listen", ["myhost:80", "192.168.1.5:8765", "[2001:db8::1]:8765"])
def test_non_loopback_listen_requires_allow_lan(listen: str) -> None:
    with pytest.raises(ValueError, match="allow_lan"):
        ApiConfig(listen=listen)
    assert ApiConfig(listen=listen, allow_lan=True).listen == listen


@pytest.mark.parametrize(
    "listen",
    [
        "8765",
        "127.0.0.1:",
        "127.0.0.1:65536",
        "::1:8765",
        "[::1]",
        ":8765",
        "127.0.0.1:٣٣",
    ],
)
def test_malformed_listen_is_rejected(listen: str) -> None:
    with pytest.raises(ValueError, match=r"host:port"):
        ApiConfig(listen=listen, allow_lan=True)


@pytest.mark.parametrize(
    ("listen", "host", "port"),
    [
        ("127.0.0.1:8765", "127.0.0.1", 8765),
        ("localhost:8765", "localhost", 8765),
        ("LOCALHOST:8765", "LOCALHOST", 8765),
        ("[::1]:8765", "::1", 8765),
        ("127.0.0.1:0", "127.0.0.1", 0),
        ("127.0.0.2:8765", "127.0.0.2", 8765),
    ],
)
def test_loopback_listen_is_accepted(listen: str, host: str, port: int) -> None:
    api = ApiConfig(listen=listen)
    assert api.host == host
    assert api.port == port


@pytest.mark.parametrize(
    ("listen", "allow_lan", "url"),
    [
        ("127.0.0.1:8765", False, "http://127.0.0.1:8765"),
        ("localhost:8765", False, "http://localhost:8765"),
        ("[::1]:8765", False, "http://[::1]:8765"),
        ("0.0.0.0:8765", True, "http://127.0.0.1:8765"),
        ("[::]:8765", True, "http://[::1]:8765"),
        ("192.168.1.5:8765", True, "http://192.168.1.5:8765"),
    ],
)
def test_client_url(listen: str, allow_lan: bool, url: str) -> None:
    assert ApiConfig(listen=listen, allow_lan=allow_lan).client_url == url


def test_invalid_listen_message_has_no_pydantic_prefix(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"api\.listen") as excinfo:
        load_config(write(tmp_path, "api:\n  listen: '8765'\n"))
    assert "Value error" not in str(excinfo.value)


@pytest.mark.parametrize("text", ["[]", "0", "false", "''", "- a\n- b\n", "42"])
def test_top_level_must_be_a_mapping(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError, match="oczekiwano mapy"):
        load_config(write(tmp_path, text))


def test_null_document_gives_defaults(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, "null\n")).api.port == 8765


def test_directory_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="nie można odczytać pliku"):
        load_config(tmp_path)


def test_unreadable_file_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_bytes(b"\xff\xfe\x00broken")
    with pytest.raises(ConfigError, match="nie można odczytać pliku"):
        load_config(path)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Brak pliku"):
        load_config(tmp_path / "brak.yaml")


def test_example_config_is_valid() -> None:
    config = load_config(REPO / "config.example.yaml")
    weather = config.section(WEATHER_SECTION)
    browser = config.section(BROWSER_SECTION)
    assert weather is not None
    assert browser.chrome_command == ["google-chrome"]


def test_example_config_is_v2_and_matches_the_migrated_v1_fixture() -> None:
    text = (REPO / "config.example.yaml").read_text(encoding="utf-8")
    assert yaml.safe_load(text)["version"] == 2
    v1 = yaml.safe_load(
        (REPO / "tests" / "fixtures" / "config_v1_full.yaml").read_text(encoding="utf-8")
    )
    migrated = config_from_raw(migrate_config_1_to_2(v1), source="v1.yaml")
    assert load_config(REPO / "config.example.yaml") == migrated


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


def test_claude_defaults(tmp_path: Path) -> None:
    claude = load_config(write(tmp_path, "")).section(CLAUDE_SECTION)
    # `CLAUDE_CONFIG_DIR` is set by the autouse `isolated_home` in conftest.py.
    assert claude.credentials_file == tmp_path / "claude" / ".credentials.json"
    assert claude.usage_interval_s == 120
    nvm_bin = Path.home() / ".nvm" / "versions" / "node" / "v20.20.2" / "bin"
    assert claude.ccusage_command == [str(nvm_bin / "node"), str(nvm_bin / "ccusage")]
    assert claude.stats_interval_s == 600


def test_claude_section(tmp_path: Path) -> None:
    text = (
        "claude:\n"
        "  credentials_file: /srv/c.json\n"
        "  usage_interval_s: 60\n"
        "  ccusage_command: [/usr/bin/node, /usr/bin/ccusage]\n"
        "  stats_interval_s: 900\n"
    )
    claude = load_config(write(tmp_path, text)).section(CLAUDE_SECTION)
    assert claude.credentials_file == Path("/srv/c.json")
    assert claude.usage_interval_s == 60
    assert claude.ccusage_command == ["/usr/bin/node", "/usr/bin/ccusage"]
    assert claude.stats_interval_s == 900


def test_claude_credentials_file_expands_home(tmp_path: Path) -> None:
    claude = load_config(write(tmp_path, "claude:\n  credentials_file: ~/x\n")).section(
        CLAUDE_SECTION
    )
    assert claude.credentials_file == tmp_path / "home" / "x"


@pytest.mark.parametrize(
    ("text", "field"),
    [
        ("  usage_interval_s: 30\n", r"claude\.usage_interval_s"),
        ("  stats_interval_s: 30\n", r"claude\.stats_interval_s"),
        ("  ccusage_command: []\n", r"claude\.ccusage_command"),
        ("  ccusage_command: ['']\n", r"claude\.ccusage_command"),
        ("  ccusage_command: [node, '']\n", r"claude\.ccusage_command"),
        ("  ccusage_command: null\n", r"claude\.ccusage_command"),
        ("  foo: 1\n", r"claude\.foo"),
    ],
)
def test_invalid_claude_section_is_rejected(tmp_path: Path, text: str, field: str) -> None:
    with pytest.raises(ConfigError, match=field):
        load_config(write(tmp_path, "claude:\n" + text))


def test_empty_ccusage_command_message_is_readable(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="niepustą listą niepustych napisów") as excinfo:
        load_config(write(tmp_path, "claude:\n  ccusage_command: []\n"))
    assert "Value error" not in str(excinfo.value)


def test_example_config_has_claude_section() -> None:
    claude = load_config(REPO / "config.example.yaml").section(CLAUDE_SECTION)
    assert claude.credentials_file == Path.home() / ".claude" / ".credentials.json"
    assert claude.usage_interval_s == 120
    assert claude.ccusage_command == EXAMPLE_CCUSAGE
    assert claude.stats_interval_s == 600
