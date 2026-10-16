"""The `macros` config section (spec §10, §13): macros, their steps, the macro board and the
built-in standup macro.
"""

import re
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal

from pydantic import Discriminator, Field, Tag, field_validator, model_validator

from zerknij.contracts.browser import TAB_GROUP_COLORS
from zerknij.core.model import Strict, located_error, value_error
from zerknij.core.sections import SecretsModel, SectionSpec
from zerknij.core.urls import is_web_url
from zerknij.modules.macros.look import FAVORITES_MAX, MACRO_COLORS, MACRO_ICONS

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")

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
_STEP_SHAPE_MESSAGE = (
    "krok musi być mapą z jednym kluczem: launch, browser.tab_group, browser.tabs, terminal, "
    "action albo wait"
)
_BROWSER_TABS_MAX = 20
_BROWSER_TAB_TITLE_MAX = 200


def _default_workdays() -> list[Weekday]:
    return ["mon", "tue", "wed", "thu", "fri"]


class StandupConfig(Strict):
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


class _Step(Strict):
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


class BrowserTab(Strict):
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


class TerminalTab(Strict):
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


class MacroConfig(Strict):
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


class MacroBoardConfig(Strict):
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


class MacrosSection(Strict):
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
            raise located_error(
                type(self).__name__, (("board", "favorites"), value_error("; ".join(unknown)))
            )
        return self


MACROS_SECTION: SectionSpec[MacrosSection, SecretsModel] = SectionSpec(
    id="macros", model=MacrosSection, default_enabled=True
)
