"""Loading and validation of config.yaml (spec §13). Unknown keys are an error."""

import ipaddress
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import InitErrorDetails, PydanticCustomError

from zerknij import paths
from zerknij.core.model import Strict as _Strict
from zerknij.core.sections import C, SecretsModel, SectionSpec
from zerknij.hubs.watch import TAB_GROUP_COLORS, check_pattern
from zerknij.integrations.chrome import is_web_url
from zerknij.macros.look import FAVORITES_MAX, MACRO_COLORS, MACRO_ICONS

_LISTEN_RE = re.compile(
    r"(?:\[(?P<v6>[0-9A-Fa-f:.]+)\]|(?P<host>[^:\[\]]+)):(?P<port>\d{1,5})", re.ASCII
)
_WILDCARD_TO_LOOPBACK = {"0.0.0.0": "127.0.0.1", "::": "::1"}
_NVM_NODE_BIN = ".nvm/versions/node/v20.20.2/bin"


def _default_ccusage_command() -> list[str]:
    """Default `claude.ccusage_command`: node and ccusage from nvm in the home directory (§13).

    Another installation sets its own paths in the `claude` section.
    """
    bin_dir = Path.home() / _NVM_NODE_BIN
    return [str(bin_dir / "node"), str(bin_dir / "ccusage")]


class ConfigError(Exception):
    """Configuration error with a message readable by a human."""


def _split_listen(listen: str) -> tuple[str, int]:
    """Split host:port (IPv6 in square brackets); ValueError on a malformed value."""
    match = _LISTEN_RE.fullmatch(listen)
    if match is None or int(match["port"]) > 65535:
        raise ValueError(f"api.listen musi mieć postać host:port, jest {listen!r}")
    return match["v6"] or match["host"], int(match["port"])


class ApiConfig(_Strict):
    listen: str = "127.0.0.1:8765"
    allow_lan: bool = False
    max_items: int = Field(default=20, ge=1, le=100)

    @property
    def host(self) -> str:
        return _split_listen(self.listen)[0]

    @property
    def port(self) -> int:
        return _split_listen(self.listen)[1]

    @property
    def client_url(self) -> str:
        """Address the local CLI uses to connect to the daemon."""
        host = _WILDCARD_TO_LOOPBACK.get(self.host, self.host)
        if ":" in host:
            host = f"[{host}]"
        return f"http://{host}:{self.port}"

    @model_validator(mode="after")
    def _check_listen(self) -> "ApiConfig":
        host = _split_listen(self.listen)[0]
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host.lower() == "localhost"
        if not loopback and not self.allow_lan:
            raise ValueError(
                f"api.listen={self.listen!r} nie jest adresem lokalnym; "
                "ustaw api.allow_lan: true, jeśli to zamierzone"
            )
        return self


class PrivacyConfig(_Strict):
    show_counts: bool = True


class LoggingConfig(_Strict):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class WeatherConfig(_Strict):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    interval_s: float = Field(default=900, ge=60)


# Name of a messenger in `watch` and in the `messengers` topic (M4).
MessengerApp = Literal["messenger", "whatsapp"]

# Every list pattern goes through `check_pattern`; the error lands in loc with an index
# (`...messenger.0`).
_WatchPattern = Annotated[str, AfterValidator(check_pattern)]


class BrowserWatch(_Strict):
    """Patterns of tabs reported by the Chrome extension (§12, §13); lists may be empty."""

    messenger: list[_WatchPattern] = Field(
        default_factory=lambda: ["https://www.facebook.com/messages/*"]
    )
    whatsapp: list[_WatchPattern] = Field(default_factory=lambda: ["https://web.whatsapp.com/*"])


class MeetConfig(_Strict):
    """Microphone and camera when auto-joining Meet (`meet.join`, §13)."""

    microphone: bool = False
    camera: bool = False


class BrowserConfig(_Strict):
    chrome_command: list[str] = Field(default_factory=lambda: ["google-chrome"])
    watch: BrowserWatch = Field(default_factory=BrowserWatch)
    unread_regex: str = r"\((\d+)\)"
    meet: MeetConfig = Field(default_factory=MeetConfig)

    @field_validator("chrome_command")
    @classmethod
    def _check_chrome_command(cls, value: list[str]) -> list[str]:
        if not value or "" in value:
            raise ValueError("chrome_command musi być niepustą listą niepustych napisów")
        return value

    @field_validator("unread_regex")
    @classmethod
    def _check_unread_regex(cls, value: str) -> str:
        try:
            pattern = re.compile(value)
        except re.error as exc:
            raise ValueError(f"niepoprawne wyrażenie regularne: {exc.msg}") from exc
        if pattern.groups < 1:
            raise ValueError(r"wyrażenie musi mieć grupę z liczbą, np. \((\d+)\)")
        return value

    @property
    def unread_pattern(self) -> re.Pattern[str]:
        """Compiled `unread_regex`; the unread count is group 1."""
        return re.compile(self.unread_regex)


# The Bitbucket slug ends up in a URL path, so no `/`, `..` or question marks.
_SLUG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*", re.ASCII)


def _https_base_url(value: str) -> str:
    """Base address `https://host[/path]` without query, fragment and trailing `/`."""
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or "?" in value or "#" in value:
        raise ValueError("musi być adresem https://host[/ścieżka], bez zapytania i fragmentu")
    return value.rstrip("/")


class JiraConfig(_Strict):
    site: str
    api_base: str | None = None
    statuses: list[str]
    interval_s: float = Field(default=60, ge=30)
    transitions_allowed: list[str] = Field(default_factory=list)

    @property
    def api_url(self) -> str:
        """API address: `api_base` (gateway for a scoped token) or `site`."""
        return self.api_base or self.site

    @field_validator("site", "api_base")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return None if value is None else _https_base_url(value)

    @field_validator("statuses")
    @classmethod
    def _check_statuses(cls, value: list[str]) -> list[str]:
        if not value or any(not status.strip() for status in value):
            raise ValueError("statuses musi być niepustą listą niepustych napisów")
        return value


class BitbucketConfig(_Strict):
    workspace: str
    repos: list[str]
    interval_s: float = Field(default=120, ge=60)

    @field_validator("workspace")
    @classmethod
    def _check_workspace(cls, value: str) -> str:
        if not _SLUG_RE.fullmatch(value):
            raise ValueError("workspace musi być slugiem (litery, cyfry, _ . -)")
        return value

    @field_validator("repos")
    @classmethod
    def _check_repos(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("repos musi być niepustą listą")
        if any(not _SLUG_RE.fullmatch(repo) for repo in value):
            raise ValueError("każde repo musi być slugiem (litery, cyfry, _ . -)")
        if len(set(value)) != len(value):
            raise ValueError("repo powtarza się na liście")
        return value


class BranchConfig(_Strict):
    ticket_regex: str = r"^([A-Z][A-Z0-9]+-\d+)"

    @property
    def pattern(self) -> re.Pattern[str]:
        """Compiled pattern; the ticket key is group 1."""
        return re.compile(self.ticket_regex)

    @field_validator("ticket_regex")
    @classmethod
    def _check_ticket_regex(cls, value: str) -> str:
        try:
            compiled = re.compile(value)
        except re.error as exc:
            raise ValueError(f"niepoprawne wyrażenie regularne: {exc.msg}") from exc
        if compiled.groups < 1:
            raise ValueError("wyrażenie musi mieć grupę z kluczem ticketu, np. ^([A-Z]+-\\d+)")
        return value


GoogleAccountName = Literal["work", "private"]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")


class GoogleAccountConfig(_Strict):
    email: str

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        if _EMAIL_RE.fullmatch(value) is None:
            raise ValueError(f"niepoprawny adres e-mail: {value!r}")
        return value


class GoogleConfig(_Strict):
    accounts: dict[GoogleAccountName, GoogleAccountConfig] = Field(min_length=1)


class CalendarConfig(_Strict):
    account: GoogleAccountName = "work"
    remind_minutes: list[Annotated[int, Field(ge=1, le=1440)]] = Field(
        default_factory=lambda: [5, 1]
    )

    @field_validator("remind_minutes")
    @classmethod
    def _check_remind_minutes(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise ValueError("remind_minutes nie może zawierać powtórzeń")
        return value


def _check_url_template(value: str) -> str:
    if not value.startswith("https://") or value.count("{id}") != 1:
        raise ValueError(
            f"adres musi zaczynać się od https:// i zawierać {{id}} dokładnie raz: {value!r}"
        )
    return value


class ChatConfig(_Strict):
    account: GoogleAccountName = "work"
    interval_s: float = Field(default=60, ge=30)
    lookback_days: int = Field(default=7, ge=1, le=30)
    url_space: str = "https://chat.google.com/app/chat/{id}"
    url_dm: str = "https://chat.google.com/app/chat/{id}"

    @field_validator("url_space", "url_dm")
    @classmethod
    def _check_urls(cls, value: str) -> str:
        return _check_url_template(value)


class TasksConfig(_Strict):
    account: GoogleAccountName = "private"
    # Google Tasks list titles or "all".
    lists: Literal["all"] | list[str] = "all"
    interval_s: float = Field(default=300, ge=60)

    @field_validator("lists")
    @classmethod
    def _check_lists(cls, value: Literal["all"] | list[str]) -> Literal["all"] | list[str]:
        if isinstance(value, list) and (not value or any(not name.strip() for name in value)):
            raise ValueError('lists to "all" albo niepusta lista niepustych tytułów list')
        return value


class WebmailUrlConfig(_Strict):
    """Fixed address of a webmail inbox (Outlook, Poczta): no link to the message (§17)."""

    url: str

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if (
            not value.startswith("https://")
            or not urlsplit(value).hostname
            or not value.isprintable()
            or " " in value
        ):
            raise ValueError(
                f"adres webmaila musi zaczynać się od https:// i mieć nazwę hosta: {value!r}"
            )
        # The address stays unchanged (the trailing `/` stays, so `_https_base_url` does not fit).
        return value


class MailAccountConfig(_Strict):
    email: str
    label: str
    webmail: Literal["gmail"] | WebmailUrlConfig

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        if _EMAIL_RE.fullmatch(value) is None:
            raise ValueError(f"niepoprawny adres e-mail: {value!r}")
        return value

    @field_validator("label")
    @classmethod
    def _check_label(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("label nie może być pusty")
        return value


class MailConfig(_Strict):
    accounts: list[MailAccountConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_unique_emails(self) -> "MailConfig":
        seen: set[str] = set()
        for account in self.accounts:
            key = account.email.casefold()
            if key in seen:
                raise ValueError(f"adres e-mail powtarza się na liście: {account.email!r}")
            seen.add(key)
        return self

    def account_for(self, email: str) -> MailAccountConfig | None:
        """First account whose address is equal after `casefold()`, otherwise `None`."""
        key = email.casefold()
        for account in self.accounts:
            if account.email.casefold() == key:
                return account
        return None


def _default_credentials_file() -> Path:
    """Default Claude Code file; `CLAUDE_CONFIG_DIR` is read when the config is created."""
    return paths.claude_dir() / ".credentials.json"


class ClaudeConfig(_Strict):
    credentials_file: Path = Field(default_factory=_default_credentials_file)
    # Undocumented limits endpoint: no more often than once a minute.
    usage_interval_s: float = Field(default=120, ge=60)
    ccusage_command: list[str] = Field(default_factory=_default_ccusage_command)
    stats_interval_s: float = Field(default=600, ge=60)

    @field_validator("credentials_file")
    @classmethod
    def _expand_credentials_file(cls, value: Path) -> Path:
        return value.expanduser()

    @field_validator("ccusage_command")
    @classmethod
    def _check_ccusage_command(cls, value: list[str]) -> list[str]:
        if not value or "" in value:
            raise ValueError("ccusage_command musi być niepustą listą niepustych napisów")
        return value


class DiscordConfig(_Strict):
    """Discord (snap): argv of the `discord.open` action; notifications and the counter come from
    the session bus.
    """

    command: list[str] = Field(default_factory=lambda: ["discord"])

    @field_validator("command")
    @classmethod
    def _check_command(cls, value: list[str]) -> list[str]:
        if not value or any(not part or "\0" in part for part in value):
            raise ValueError(
                "discord.command musi być niepustą listą niepustych napisów bez znaku NUL"
            )
        return value


# --- Media and macros (M7, spec §10, §13) ---

DEFAULT_STEP_TIMEOUT_S = 30.0
WAIT_TIMEOUT_MARGIN_S = 5.0
MAX_STEP_TIMEOUT_S = 600.0
MACRO_ID_PATTERN = r"^[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)*$"
MACRO_ID_MAX = 64
STEP_KINDS: tuple[str, ...] = (
    "launch",
    "browser.tab_group",
    "browser.tabs",
    "terminal",
    "action",
    "wait",
)
# Built-in macros are created in the daemon; the config cannot take their ids.
BUILTIN_MACRO_IDS: tuple[str, ...] = ("standup", "branch.open_ticket")
DEFAULT_EXCLUDE_BRANCHES: list[str] = [
    "origin/HEAD",
    "origin/master",
    "origin/main",
    "origin/develop",
    "origin/stable*",
    "origin/release*",
]

Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
# Numbering as in `date.weekday()`.
WEEKDAY_INDEX: dict[Weekday, int] = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}

_MACRO_ID_RE = re.compile(MACRO_ID_PATTERN)
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*", re.ASCII)
_ACTION_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
# A process name in the kernel has at most 15 characters, and `pgrep -x` compares exactly that.
_PROCESS_NAME_MAX = 15
_PLAYER_RE = re.compile(r"[A-Za-z_-][A-Za-z0-9_-]*(\.[A-Za-z_-][A-Za-z0-9_-]*)*", re.ASCII)
_PLAYER_MAX = 200
_STEP_SHAPE_MESSAGE = (
    "krok musi być mapą z jednym kluczem: launch, browser.tab_group, browser.tabs, terminal, "
    "action albo wait"
)
_BROWSER_TABS_MAX = 20
_BROWSER_TAB_TITLE_MAX = 200


class MediaConfig(_Strict):
    """MPRIS player watched by the `media` topic (name without the bus prefix)."""

    player: str = "spotify"

    @field_validator("player")
    @classmethod
    def _check_player(cls, value: str) -> str:
        if len(value) > _PLAYER_MAX or _PLAYER_RE.fullmatch(value) is None:
            raise ValueError("niepoprawna nazwa odtwarzacza MPRIS")
        return value

    @property
    def bus_name(self) -> str:
        return "org.mpris.MediaPlayer2." + self.player


def _default_workdays() -> list[Weekday]:
    return ["mon", "tue", "wed", "thu", "fri"]


class StandupConfig(_Strict):
    repos: list[Path]
    author_email: str
    from_status: str = "In Dev"
    to_status: str = "To Test"
    exclude_branches: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDE_BRANCHES))
    workdays: list[Weekday] = Field(default_factory=_default_workdays)

    @field_validator("repos")
    @classmethod
    def _check_repos(cls, value: list[Path]) -> list[Path]:
        repos = [repo.expanduser() for repo in value]
        if (
            not repos
            or any(not repo.is_absolute() for repo in repos)
            or len(set(repos)) != len(repos)
        ):
            raise ValueError("repos: ścieżki bezwzględne, bez powtórzeń")
        return repos

    @field_validator("author_email")
    @classmethod
    def _check_author_email(cls, value: str) -> str:
        if _EMAIL_RE.fullmatch(value) is None:
            raise ValueError(f"niepoprawny adres e-mail: {value}")
        return value

    @field_validator("from_status", "to_status")
    @classmethod
    def _check_status(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("nazwa statusu nie może być pusta")
        return value

    @field_validator("exclude_branches")
    @classmethod
    def _check_exclude_branches(cls, value: list[str]) -> list[str]:
        if any(
            not pattern
            or any(char.isspace() for char in pattern)
            or pattern.startswith(("-", "refs/"))
            for pattern in value
        ):
            raise ValueError("exclude_branches: wzorzec jak origin/master, bez refs/ i spacji")
        return value

    @field_validator("workdays")
    @classmethod
    def _check_workdays(cls, value: list[Weekday]) -> list[Weekday]:
        if not value or len(set(value)) != len(value):
            raise ValueError("workdays: co najmniej jeden dzień, bez powtórzeń")
        return value


class _Step(_Strict):
    """Shared part of macro steps; in YAML a step is a map `{<KIND>: {fields}}`."""

    KIND: ClassVar[str]

    continue_on_error: bool = False
    timeout_s: float | None = Field(default=None, gt=0, le=MAX_STEP_TIMEOUT_S)

    @model_validator(mode="before")
    @classmethod
    def _unwrap_kind(cls, data: Any) -> Any:
        if isinstance(data, dict) and len(data) == 1 and cls.KIND in data:
            return data[cls.KIND]
        return data

    def _default_timeout_s(self) -> float:
        return DEFAULT_STEP_TIMEOUT_S

    @property
    def effective_timeout_s(self) -> float:
        return self.timeout_s if self.timeout_s is not None else self._default_timeout_s()


class LaunchStep(_Step):
    KIND: ClassVar[str] = "launch"

    argv: list[str]
    skip_if_running: str | None = None
    env: dict[str, str] = Field(default_factory=dict)

    @field_validator("argv")
    @classmethod
    def _check_argv(cls, value: list[str]) -> list[str]:
        if not value or any(not arg or "\0" in arg for arg in value):
            raise ValueError("argv: niepuste elementy bez znaku NUL")
        return value

    @field_validator("skip_if_running")
    @classmethod
    def _check_skip_if_running(cls, value: str | None) -> str | None:
        if value is not None and (
            not 1 <= len(value) <= _PROCESS_NAME_MAX
            or "/" in value
            or any(char.isspace() or not char.isprintable() for char in value)
        ):
            raise ValueError(
                f"skip_if_running: najwyżej {_PROCESS_NAME_MAX} znaków (pgrep -x porównuje "
                f"nazwę procesu obciętą przez jądro do {_PROCESS_NAME_MAX} znaków)"
            )
        return value

    @field_validator("env")
    @classmethod
    def _check_env(cls, value: dict[str, str]) -> dict[str, str]:
        if any(
            _ENV_NAME_RE.fullmatch(name) is None or "\0" in text for name, text in value.items()
        ):
            raise ValueError("niepoprawna nazwa zmiennej środowiskowej")
        return value


class TabGroupStep(_Step):
    KIND: ClassVar[str] = "browser.tab_group"

    title: str
    color: str
    urls: list[str]

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        if not 1 <= len(value) <= 64 or not value.isprintable():
            raise ValueError("title: 1–64 drukowalne znaki")
        return value

    @field_validator("color")
    @classmethod
    def _check_color(cls, value: str) -> str:
        if value not in TAB_GROUP_COLORS:
            raise ValueError(f"nieznany kolor {value}; dozwolone: {', '.join(TAB_GROUP_COLORS)}")
        return value

    @field_validator("urls")
    @classmethod
    def _check_urls(cls, value: list[str]) -> list[str]:
        if not 1 <= len(value) <= 20 or not all(is_web_url(url) for url in value):
            raise ValueError("urls: oczekiwano 1–20 adresów http(s)")
        return value


class BrowserTab(_Strict):
    """Card of the `browser.tabs` step; in YAML just the address or a map `{url, title}`.

    `title` is a fragment of the tab title (case-insensitive), e.g. a Gmail account address:
    tabs of two accounts differ after the redirect only by the `/u/<n>/` number.
    """

    url: str
    title: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _from_url(cls, data: Any) -> Any:
        return {"url": data} if isinstance(data, str) else data

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if not is_web_url(value):
            raise ValueError("url: oczekiwano adresu http(s)")
        return value

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str | None) -> str | None:
        if value is not None and (
            not 1 <= len(value) <= _BROWSER_TAB_TITLE_MAX or not value.isprintable()
        ):
            raise ValueError(f"title: 1–{_BROWSER_TAB_TITLE_MAX} drukowalne znaki")
        return value


class BrowserTabsStep(_Step):
    """Chrome tabs without a group: existing ones stay open, missing ones are added (no
    duplicates).
    """

    KIND: ClassVar[str] = "browser.tabs"

    tabs: list[BrowserTab]

    @field_validator("tabs")
    @classmethod
    def _check_tabs(cls, value: list[BrowserTab]) -> list[BrowserTab]:
        if not 1 <= len(value) <= _BROWSER_TABS_MAX:
            raise ValueError(f"tabs: oczekiwano 1–{_BROWSER_TABS_MAX} kart")
        return value


class TerminalTab(_Strict):
    cwd: Path
    command: str | None = None

    @field_validator("cwd")
    @classmethod
    def _check_cwd(cls, value: Path) -> Path:
        cwd = value.expanduser()
        if not cwd.is_absolute() or not str(cwd).isprintable():
            raise ValueError("cwd musi być ścieżką bezwzględną")
        return cwd

    @field_validator("command")
    @classmethod
    def _check_command(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or any(char in value for char in "\n\r\0")):
            raise ValueError("command: jedna niepusta linia")
        return value


class TerminalStep(_Step):
    KIND: ClassVar[str] = "terminal"

    tabs: list[TerminalTab] = Field(min_length=1, max_length=10)


class ActionStep(_Step):
    KIND: ClassVar[str] = "action"

    name: str
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if _ACTION_NAME_RE.fullmatch(value) is None:
            raise ValueError("niepoprawna nazwa akcji")
        return value


class WaitStep(_Step):
    KIND: ClassVar[str] = "wait"

    seconds: float = Field(gt=0, le=300)

    @model_validator(mode="after")
    def _check_timeout(self) -> "WaitStep":
        if self.timeout_s is not None and self.timeout_s <= self.seconds:
            raise ValueError("timeout_s musi być większy niż seconds")
        return self

    def _default_timeout_s(self) -> float:
        return self.seconds + WAIT_TIMEOUT_MARGIN_S


MacroStep = LaunchStep | TabGroupStep | BrowserTabsStep | TerminalStep | ActionStep | WaitStep


def _step_tag(value: Any) -> str | None:
    """Step kind from raw YAML (`{kind: fields}`) or from a ready object; otherwise `None`."""
    if isinstance(value, _Step):
        return value.KIND
    if isinstance(value, dict) and len(value) == 1:
        (kind,) = value
        if kind in STEP_KINDS:
            return str(kind)
    return None


_StepField = Annotated[
    Annotated[LaunchStep, Tag("launch")]
    | Annotated[TabGroupStep, Tag("browser.tab_group")]
    | Annotated[BrowserTabsStep, Tag("browser.tabs")]
    | Annotated[TerminalStep, Tag("terminal")]
    | Annotated[ActionStep, Tag("action")]
    | Annotated[WaitStep, Tag("wait")],
    Discriminator(
        _step_tag, custom_error_type="invalid_step", custom_error_message=_STEP_SHAPE_MESSAGE
    ),
]


class MacroConfig(_Strict):
    id: str
    label: str
    steps: list[_StepField] = Field(min_length=1, max_length=50)
    icon: str | None = None
    color: str | None = None

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        if len(value) > MACRO_ID_MAX or _MACRO_ID_RE.fullmatch(value) is None:
            raise ValueError("niepoprawne id makra")
        if value in BUILTIN_MACRO_IDS:
            raise ValueError(f"id {value} jest zarezerwowane dla makra wbudowanego")
        return value

    @field_validator("label")
    @classmethod
    def _check_label(cls, value: str) -> str:
        label = value.strip()
        if not 1 <= len(label) <= 64:
            raise ValueError("label nie może być pusty ani dłuższy niż 64 znaki")
        return label

    @field_validator("icon")
    @classmethod
    def _check_icon(cls, value: str | None) -> str | None:
        if value is not None and value not in MACRO_ICONS:
            raise ValueError(f"nieznana ikona {value}; dozwolone: {', '.join(MACRO_ICONS)}")
        return value

    @field_validator("color")
    @classmethod
    def _check_color(cls, value: str | None) -> str | None:
        if value is not None and value not in MACRO_COLORS:
            raise ValueError(f"nieznany kolor {value}; dozwolone: {', '.join(MACRO_COLORS)}")
        return value


class MacroBoardConfig(_Strict):
    """Macro board on the display: favorite macros (state rows on the Macros screen, in that
    order).
    """

    favorites: list[str] = Field(default_factory=list, max_length=FAVORITES_MAX)

    @field_validator("favorites")
    @classmethod
    def _check_unique_favorites(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        for macro_id in value:
            if macro_id in seen:
                raise ValueError(f"id {macro_id} powtarza się")
            seen.add(macro_id)
        return value


class UiConfig(_Strict):
    """Display client: directory with the built `index.html`, served under `/ui/`."""

    dir: Path | None = None

    @field_validator("dir")
    @classmethod
    def _check_dir(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        value = value.expanduser()
        if not value.is_absolute():
            raise ValueError("ui.dir musi być ścieżką bezwzględną (albo zaczynać się od ~)")
        return value


class DisplayUsbConfig(_Strict):
    """Display board over USB (`/dev/ttyACM*`, 303a:1001).

    With `false` the daemon does not touch serial ports or sysfs.
    """

    enabled: bool = True


class AtlassianSection(_Strict):
    """Jira, Bitbucket and the working repo of this machine (`branch.*` actions)."""

    jira: JiraConfig | None = None
    bitbucket: BitbucketConfig | None = None
    dev_repo: Path | None = None
    branch: BranchConfig = Field(default_factory=BranchConfig)

    @field_validator("dev_repo")
    @classmethod
    def _expand_dev_repo(cls, value: Path | None) -> Path | None:
        return None if value is None else value.expanduser()


class GoogleSection(_Strict):
    """Google accounts and the calendar, chat and tasks read from them."""

    # Absent next to calendar, chat or tasks is reported by the account check below (it
    # names the missing account); an explicit mapping needs at least one account.
    accounts: dict[GoogleAccountName, GoogleAccountConfig] = Field(
        default_factory=dict, min_length=1
    )
    calendar: CalendarConfig | None = None
    chat: ChatConfig | None = None
    tasks: TasksConfig | None = None

    @model_validator(mode="after")
    def _check_google_accounts(self) -> "GoogleSection":
        missing = [
            f"{name}.account: konto {section.account} nie ma wpisu w google.accounts"
            for name, section in (
                ("calendar", self.calendar),
                ("chat", self.chat),
                ("tasks", self.tasks),
            )
            if section is not None and section.account not in self.accounts
        ]
        if missing:
            raise ValueError("; ".join(missing))
        if not self.accounts and (self.calendar, self.chat, self.tasks) == (None, None, None):
            # An empty section: the same error as a required field.
            missing_error = PydanticCustomError("missing", "Field required")
            raise _located_error(type(self).__name__, ("accounts",), missing_error)
        return self


def _value_error(message: str) -> PydanticCustomError:
    return PydanticCustomError("value_error", "{message}", {"message": message})


def _located_error(model: str, loc: tuple[str, ...], error: PydanticCustomError) -> ValidationError:
    """A validation error at `loc` inside the model (a model validator has no location)."""
    return ValidationError.from_exception_data(
        model, [InitErrorDetails(type=error, loc=loc, input=None)]
    )


class MacrosSection(_Strict):
    """Macros, the macro board on the display and the built-in standup macro."""

    items: list[MacroConfig] = Field(default_factory=list)
    board: MacroBoardConfig | None = None
    standup: StandupConfig | None = None

    @field_validator("items")
    @classmethod
    def _check_unique_macro_ids(cls, value: list[MacroConfig]) -> list[MacroConfig]:
        seen: set[str] = set()
        for macro in value:
            if macro.id in seen:
                raise ValueError(f"id makra {macro.id} powtarza się")
            seen.add(macro.id)
        return value

    @model_validator(mode="after")
    def _check_favorites_exist(self) -> "MacrosSection":
        if self.board is None:
            return self
        known = {macro.id for macro in self.items} | set(BUILTIN_MACRO_IDS)
        unknown = [
            f"nieznane makro {macro_id}"
            for macro_id in self.board.favorites
            if macro_id not in known
        ]
        if unknown:
            raise _located_error(
                type(self).__name__, ("board", "favorites"), _value_error("; ".join(unknown))
            )
        return self


WEATHER_SECTION: SectionSpec[WeatherConfig, SecretsModel] = SectionSpec(
    id="weather", model=WeatherConfig
)
ATLASSIAN_SECTION: SectionSpec[AtlassianSection, SecretsModel] = SectionSpec(
    id="atlassian", model=AtlassianSection
)
GOOGLE_SECTION: SectionSpec[GoogleSection, SecretsModel] = SectionSpec(
    id="google", model=GoogleSection
)
CLAUDE_SECTION: SectionSpec[ClaudeConfig, SecretsModel] = SectionSpec(
    id="claude", model=ClaudeConfig, default_enabled=True
)
BROWSER_SECTION: SectionSpec[BrowserConfig, SecretsModel] = SectionSpec(
    id="browser", model=BrowserConfig, default_enabled=True
)
MAIL_SECTION: SectionSpec[MailConfig, SecretsModel] = SectionSpec(id="mail", model=MailConfig)
MEDIA_SECTION: SectionSpec[MediaConfig, SecretsModel] = SectionSpec(
    id="media", model=MediaConfig, default_enabled=True
)
DISCORD_SECTION: SectionSpec[DiscordConfig, SecretsModel] = SectionSpec(
    id="discord", model=DiscordConfig
)
MACROS_SECTION: SectionSpec[MacrosSection, SecretsModel] = SectionSpec(
    id="macros", model=MacrosSection, default_enabled=True
)
# Sections not owned by a module yet; plan 2 moves them into modules one by one.
UNMIGRATED_SECTIONS: tuple[SectionSpec[Any, Any], ...] = (
    WEATHER_SECTION,
    ATLASSIAN_SECTION,
    GOOGLE_SECTION,
    CLAUDE_SECTION,
    BROWSER_SECTION,
    MAIL_SECTION,
    MEDIA_SECTION,
    DISCORD_SECTION,
    MACROS_SECTION,
)


def known_sections() -> tuple[SectionSpec[Any, Any], ...]:
    """Every section a config may have."""
    return UNMIGRATED_SECTIONS


class Config(_Strict):
    """Core keys as fields; every other top-level key is a section (`config_from_raw`)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    version: Literal[2] = 2
    api: ApiConfig = Field(default_factory=ApiConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    ui: UiConfig = Field(default_factory=UiConfig)
    display_usb: DisplayUsbConfig = Field(default_factory=DisplayUsbConfig)
    # Validated section models by section id (internal; not a YAML key).
    sections: dict[str, BaseModel] = Field(default_factory=dict)

    def section(self, spec: SectionSpec[C, Any]) -> C | None:
        """The section's model; its defaults when absent and enabled by default, else None."""
        model = self.sections.get(spec.id)
        if model is None:
            return spec.model() if spec.default_enabled else None
        if not isinstance(model, spec.model):
            raise TypeError(
                f"section {spec.id} holds {type(model).__name__}, not {spec.model.__name__}"
            )
        return model

    def _enabled(self, spec: SectionSpec[C, Any]) -> C:
        model = self.section(spec)
        assert model is not None  # enabled by default
        return model

    # Read-only views of the v1 layout, kept while the callers move to `section()`.

    @property
    def weather(self) -> WeatherConfig | None:
        return self.section(WEATHER_SECTION)

    @property
    def jira(self) -> JiraConfig | None:
        atlassian = self.section(ATLASSIAN_SECTION)
        return None if atlassian is None else atlassian.jira

    @property
    def bitbucket(self) -> BitbucketConfig | None:
        atlassian = self.section(ATLASSIAN_SECTION)
        return None if atlassian is None else atlassian.bitbucket

    @property
    def dev_repo(self) -> Path | None:
        atlassian = self.section(ATLASSIAN_SECTION)
        return None if atlassian is None else atlassian.dev_repo

    @property
    def branch(self) -> BranchConfig:
        atlassian = self.section(ATLASSIAN_SECTION)
        return BranchConfig() if atlassian is None else atlassian.branch

    @property
    def google(self) -> GoogleConfig | None:
        google = self.section(GOOGLE_SECTION)
        if google is None or not google.accounts:
            return None
        return GoogleConfig(accounts=google.accounts)

    @property
    def calendar(self) -> CalendarConfig | None:
        google = self.section(GOOGLE_SECTION)
        return None if google is None else google.calendar

    @property
    def chat(self) -> ChatConfig | None:
        google = self.section(GOOGLE_SECTION)
        return None if google is None else google.chat

    @property
    def tasks(self) -> TasksConfig | None:
        google = self.section(GOOGLE_SECTION)
        return None if google is None else google.tasks

    @property
    def claude(self) -> ClaudeConfig:
        return self._enabled(CLAUDE_SECTION)

    @property
    def browser(self) -> BrowserConfig:
        return self._enabled(BROWSER_SECTION)

    @property
    def mail(self) -> MailConfig | None:
        return self.section(MAIL_SECTION)

    @property
    def media(self) -> MediaConfig:
        return self._enabled(MEDIA_SECTION)

    @property
    def discord(self) -> DiscordConfig | None:
        return self.section(DISCORD_SECTION)

    @property
    def macros(self) -> list[MacroConfig]:
        return self._enabled(MACROS_SECTION).items

    @property
    def macro_board(self) -> MacroBoardConfig | None:
        return self._enabled(MACROS_SECTION).board

    @property
    def standup(self) -> StandupConfig | None:
        return self._enabled(MACROS_SECTION).standup


_CORE_KEYS = frozenset(Config.model_fields) - {"sections"}


def _error_lines(exc: ValidationError, prefix: tuple[str, ...] = ()) -> list[str]:
    lines = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in (*prefix, *err["loc"])) or "(całość)"
        lines.append(f"  - {loc}: {err['msg'].removeprefix('Value error, ')}")
    return lines


def config_from_raw(
    raw: Mapping[str, Any],
    *,
    source: str,
    sections: Sequence[SectionSpec[Any, Any]] | None = None,
) -> Config:
    """Validate a raw config (v1 is migrated in memory); every error in one ConfigError.

    `source` names the config in errors; `sections` are the known sections
    (default `known_sections()`).
    """
    # Imported here: config_migration imports ConfigError from this module.
    from zerknij.config_migration import CONFIG_VERSION, config_version, migrate_config_1_to_2

    try:
        version = config_version(raw)
    except ConfigError as exc:
        raise ConfigError(f"{source}: {exc}") from exc
    if version == 1:
        raw = migrate_config_1_to_2(raw)
    elif version != CONFIG_VERSION:
        raise ConfigError(
            f"{source}: nieobsługiwana wersja konfiguracji {version} "
            f"(obsługiwana: {CONFIG_VERSION})"
        )
    specs = {spec.id: spec for spec in (known_sections() if sections is None else sections)}
    lines: list[str] = []
    config: Config | None = None
    try:
        config = Config.model_validate({k: v for k, v in raw.items() if k in _CORE_KEYS})
    except ValidationError as exc:
        lines += _error_lines(exc)
    models: dict[str, BaseModel] = {}
    for key, value in raw.items():
        if key in _CORE_KEYS:
            continue
        spec = specs.get(key)
        if spec is None:
            lines.append(f"  - {key}: nieznany klucz")
            continue
        if value is None and not spec.default_enabled:
            continue  # an empty optional section is an absent one
        try:
            models[key] = spec.model.model_validate(value)
        except ValidationError as exc:
            lines += _error_lines(exc, (key,))
    if lines or config is None:
        raise ConfigError("\n".join([f"{source}: błędy konfiguracji:", *lines]))
    return config.model_copy(update={"sections": models})


def load_config(path: Path) -> Config:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"Brak pliku konfiguracji {path} (wzór: config.example.yaml)") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: nie można odczytać pliku: {exc}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: niepoprawny YAML: {exc}") from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: oczekiwano mapy na najwyższym poziomie")
    return config_from_raw(raw, source=str(path))
