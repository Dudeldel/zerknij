"""The `media`, `standup` and `macros` sections in the config (spec §10, §13, M7)."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from zerknij import config as config_module
from zerknij.config import (
    BUILTIN_MACRO_IDS,
    DEFAULT_EXCLUDE_BRANCHES,
    DEFAULT_STEP_TIMEOUT_S,
    MACROS_SECTION,
    MAX_STEP_TIMEOUT_S,
    MEDIA_SECTION,
    STEP_KINDS,
    WAIT_TIMEOUT_MARGIN_S,
    WEEKDAY_INDEX,
    ActionStep,
    BrowserTab,
    BrowserTabsStep,
    Config,
    ConfigError,
    LaunchStep,
    MacroBoardConfig,
    MacrosSection,
    MediaConfig,
    StandupConfig,
    TabGroupStep,
    TerminalStep,
    TerminalTab,
    WaitStep,
    load_config,
)
from zerknij.contracts import browser as contracts_browser
from zerknij.macros.look import FAVORITES_MAX, MACRO_COLORS, MACRO_ICONS
from zerknij.modules.browser import hub as browser

REPO = Path(__file__).parents[1]

EXAMPLE = """\
macros:
  - id: startup
    label: Start dnia
    steps:
      - browser.tab_group: {title: komunikacja, color: blue, urls: [https://chat.google.com/]}
      - launch: {argv: [discord], skip_if_running: Discord}
      - terminal: {tabs: [{cwd: /home/user/work/app}, {cwd: /home/user/work/app, command: claude}]}
      - action: {name: source.refresh, params: {topic: jira}, continue_on_error: true}
      - wait: {seconds: 2}
"""

STANDUP = "standup:\n  repos: [/r]\n  author_email: a@example.invalid\n"


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def config_error(tmp_path: Path, text: str) -> str:
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, text))
    return str(info.value)


def macros_of(config: Config) -> MacrosSection:
    macros = config.section(MACROS_SECTION)
    assert macros is not None  # enabled by default
    return macros


def macro_yaml(*steps: str, macro_id: str = "m", label: str = "M") -> str:
    lines = ["macros:", f"  - id: {macro_id}", f"    label: {label}", "    steps:"]
    lines += [f"      - {step}" for step in steps]
    return "\n".join(lines) + "\n"


def step_error(tmp_path: Path, step: str) -> str:
    return config_error(tmp_path, macro_yaml(step))


def load_step(tmp_path: Path, step: str) -> Any:
    return macros_of(load_config(write(tmp_path, macro_yaml(step)))).items[0].steps[0]


# --- example from §10.2 ---


def test_example_steps_have_kinds_and_timeouts(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, EXAMPLE))
    macros = config.section(MACROS_SECTION)
    steps = macros.items[0].steps
    assert [type(step) for step in steps] == [
        TabGroupStep,
        LaunchStep,
        TerminalStep,
        ActionStep,
        WaitStep,
    ]
    assert [step.KIND for step in steps] == [
        "browser.tab_group",
        "launch",
        "terminal",
        "action",
        "wait",
    ]
    assert [step.effective_timeout_s for step in steps] == [30, 30, 30, 30, 7]
    assert [step.continue_on_error for step in steps] == [False, False, False, True, False]
    terminal = steps[2]
    assert isinstance(terminal, TerminalStep)
    assert terminal.tabs[0].cwd == Path("/home/user/work/app")
    assert terminal.tabs[1].command == "claude"
    action = steps[3]
    assert isinstance(action, ActionStep)
    assert action.params == {"topic": "jira"}


def test_constants() -> None:
    assert STEP_KINDS == (
        "launch",
        "browser.tab_group",
        "browser.tabs",
        "terminal",
        "action",
        "wait",
    )
    assert BUILTIN_MACRO_IDS == ("standup", "branch.open_ticket")
    assert DEFAULT_STEP_TIMEOUT_S == 30.0
    assert WAIT_TIMEOUT_MARGIN_S == 5.0
    assert MAX_STEP_TIMEOUT_S == 600.0
    assert WEEKDAY_INDEX == {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
    assert DEFAULT_EXCLUDE_BRANCHES == [
        "origin/HEAD",
        "origin/master",
        "origin/main",
        "origin/develop",
        "origin/stable*",
        "origin/release*",
    ]
    assert config_module.MACRO_ID_MAX == 64


def test_explicit_timeout_wins(tmp_path: Path) -> None:
    step = load_step(tmp_path, "wait: {seconds: 2, timeout_s: 10}")
    assert step.effective_timeout_s == 10
    step = load_step(tmp_path, "launch: {argv: [x], timeout_s: 5}")
    assert step.effective_timeout_s == 5


def test_tilde_in_cwd_and_repos_expands_under_home(tmp_path: Path) -> None:
    text = macro_yaml("terminal: {tabs: [{cwd: ~/repo}]}") + (
        "standup:\n  repos: [~/repo]\n  author_email: a@example.invalid\n"
    )
    config = load_config(write(tmp_path, text))
    macros = config.section(MACROS_SECTION)
    home = tmp_path / "home"
    step = macros.items[0].steps[0]
    assert isinstance(step, TerminalStep)
    assert step.tabs[0].cwd == home / "repo"
    assert macros.standup is not None
    assert macros.standup.repos == [home / "repo"]


# --- step shape ------

STEP_SHAPE = (
    "krok musi być mapą z jednym kluczem: launch, browser.tab_group, browser.tabs, terminal, "
    "action albo wait"
)


@pytest.mark.parametrize(
    "step",
    [
        "{launch: {argv: [x]}, wait: {seconds: 1}}",
        "launch",
        "{run: {argv: [x]}}",
        "{}",
        "[launch]",
    ],
)
def test_bad_step_shape(tmp_path: Path, step: str) -> None:
    message = step_error(tmp_path, step)
    assert STEP_SHAPE in message
    assert "macros.items.0.steps.0" in message


def test_bad_step_location_has_its_index(tmp_path: Path) -> None:
    text = macro_yaml("wait: {seconds: 1}", "launch")
    assert "macros.items.0.steps.1" in config_error(tmp_path, text)


def test_unknown_step_field_is_an_error(tmp_path: Path) -> None:
    message = step_error(tmp_path, "wait: {seconds: 1, nope: 1}")
    assert "nope" in message
    assert "macros.items.0.steps.0" in message


def test_step_with_null_body_is_an_error(tmp_path: Path) -> None:
    assert "macros.items.0.steps.0" in step_error(tmp_path, "wait:")


# --- validation table: id, label, steps ---


@pytest.mark.parametrize("macro_id", ["Startup", "1a", "a b", "a..b", "-a", "a" * 65, '"a\\n"'])
def test_bad_macro_id(tmp_path: Path, macro_id: str) -> None:
    message = config_error(tmp_path, macro_yaml("wait: {seconds: 1}", macro_id=macro_id))
    assert "niepoprawne id makra" in message
    assert "macros.items.0.id" in message


@pytest.mark.parametrize("macro_id", ["a", "my-macro_1", "a.b.c", "a" * 64])
def test_good_macro_id(tmp_path: Path, macro_id: str) -> None:
    config = load_config(write(tmp_path, macro_yaml("wait: {seconds: 1}", macro_id=macro_id)))
    macros = config.section(MACROS_SECTION)
    assert macros.items[0].id == macro_id


@pytest.mark.parametrize("macro_id", ["standup", "branch.open_ticket"])
def test_builtin_macro_id_is_reserved(tmp_path: Path, macro_id: str) -> None:
    message = config_error(tmp_path, macro_yaml("wait: {seconds: 1}", macro_id=macro_id))
    assert f"id {macro_id} jest zarezerwowane dla makra wbudowanego" in message


def test_duplicate_macro_id(tmp_path: Path) -> None:
    one = macro_yaml("wait: {seconds: 1}", macro_id="startup")
    two = one.removeprefix("macros:\n")
    message = config_error(tmp_path, one + two)
    assert "id makra startup powtarza się" in message


@pytest.mark.parametrize("label", ['""', '"   "', '"' + "a" * 65 + '"'])
def test_bad_label(tmp_path: Path, label: str) -> None:
    message = config_error(tmp_path, macro_yaml("wait: {seconds: 1}", label=label))
    assert "label nie może być pusty ani dłuższy niż 64 znaki" in message
    assert "macros.items.0.label" in message


def test_label_is_trimmed_and_64_chars_pass(tmp_path: Path) -> None:
    label = "a" * 64
    config = load_config(write(tmp_path, macro_yaml("wait: {seconds: 1}", label=f'" {label} "')))
    macros = config.section(MACROS_SECTION)
    assert macros.items[0].label == label


def test_steps_count_bounds(tmp_path: Path) -> None:
    assert "macros.items.0.steps" in config_error(
        tmp_path, "macros:\n  - {id: m, label: M, steps: []}\n"
    )
    fifty = macro_yaml(*["wait: {seconds: 1}"] * 50)
    assert len(macros_of(load_config(write(tmp_path, fifty))).items[0].steps) == 50
    assert "macros.items.0.steps" in config_error(
        tmp_path, macro_yaml(*["wait: {seconds: 1}"] * 51)
    )


@pytest.mark.parametrize("timeout", ["0", "-1", "600.5"])
def test_bad_timeout(tmp_path: Path, timeout: str) -> None:
    message = step_error(tmp_path, f"launch: {{argv: [x], timeout_s: {timeout}}}")
    assert "macros.items.0.steps.0" in message
    assert "timeout_s" in message


def test_max_timeout_passes(tmp_path: Path) -> None:
    assert load_step(tmp_path, "launch: {argv: [x], timeout_s: 600}").timeout_s == 600


# --- launch ---


@pytest.mark.parametrize("argv", ["[]", '[""]', '[x, ""]', '["a\\0b"]', "[1]"])
def test_bad_argv(tmp_path: Path, argv: str) -> None:
    message = step_error(tmp_path, f"launch: {{argv: {argv}}}")
    assert "macros.items.0.steps.0" in message
    assert "argv" in message


def test_argv_messages(tmp_path: Path) -> None:
    assert "argv: niepuste elementy bez znaku NUL" in step_error(tmp_path, "launch: {argv: []}")
    assert "argv: niepuste elementy bez znaku NUL" in step_error(tmp_path, 'launch: {argv: [""]}')
    assert "argv: niepuste elementy bez znaku NUL" in step_error(
        tmp_path, 'launch: {argv: ["a\\0b"]}'
    )


@pytest.mark.parametrize(
    "name", ['""', "a" * 16, '"a b"', '"a/b"', '"a\\tb"', '"a\\0b"', '"a\\u001bb"', '"a\\nb"']
)
def test_bad_skip_if_running(tmp_path: Path, name: str) -> None:
    message = step_error(tmp_path, f"launch: {{argv: [x], skip_if_running: {name}}}")
    assert (
        "skip_if_running: najwyżej 15 znaków (pgrep -x porównuje nazwę procesu "
        "obciętą przez jądro do 15 znaków)" in message
    )
    assert "macros.items.0.steps.0" in message


def test_skip_if_running_with_15_chars_passes(tmp_path: Path) -> None:
    step = load_step(tmp_path, f"launch: {{argv: [x], skip_if_running: {'a' * 15}}}")
    assert step.skip_if_running == "a" * 15


@pytest.mark.parametrize("env", ["{1A: x}", '{"A B": x}', '{"": x}', '{A: "a\\0b"}', '{"A-B": x}'])
def test_bad_env(tmp_path: Path, env: str) -> None:
    message = step_error(tmp_path, f"launch: {{argv: [x], env: {env}}}")
    assert "niepoprawna nazwa zmiennej środowiskowej" in message
    assert "macros.items.0.steps.0" in message


def test_good_env_and_defaults(tmp_path: Path) -> None:
    step = load_step(tmp_path, "launch: {argv: [x], env: {_A1: v, B: ''}}")
    assert step.env == {"_A1": "v", "B": ""}
    assert load_step(tmp_path, "launch: {argv: [x]}").env == {}
    assert load_step(tmp_path, "launch: {argv: [x]}").skip_if_running is None


# --- browser.tab_group ---


def tab_group(**fields: str) -> str:
    base = {"title": "t", "color": "blue", "urls": "[https://a.example.invalid/]"}
    base.update(fields)
    return "browser.tab_group: {" + ", ".join(f"{k}: {v}" for k, v in base.items()) + "}"


@pytest.mark.parametrize("title", ['""', '"' + "a" * 65 + '"', '"a\\nb"'])
def test_bad_tab_group_title(tmp_path: Path, title: str) -> None:
    message = step_error(tmp_path, tab_group(title=title))
    assert "title: 1–64 drukowalne znaki" in message
    assert "macros.items.0.steps.0" in message


def test_tab_group_title_with_64_chars_passes(tmp_path: Path) -> None:
    assert load_step(tmp_path, tab_group(title="a" * 64)).title == "a" * 64


def test_bad_tab_group_color(tmp_path: Path) -> None:
    message = step_error(tmp_path, tab_group(color="magenta"))
    assert "macros.items.0.steps.0" in message
    assert (
        "nieznany kolor magenta; dozwolone: grey, blue, red, yellow, green, pink, purple, "
        "cyan, orange" in message
    )


@pytest.mark.parametrize(
    "urls",
    [
        "[]",
        "[ftp://a.example.invalid/]",
        "[javascript:alert(1)]",
        "[--renderer-cmd-prefix=x]",
        '[""]',
        "[" + ", ".join(["https://a.example.invalid/"] * 21) + "]",
    ],
)
def test_bad_tab_group_urls(tmp_path: Path, urls: str) -> None:
    message = step_error(tmp_path, tab_group(urls=urls))
    assert "urls: oczekiwano 1–20 adresów http(s)" in message
    assert "macros.items.0.steps.0" in message


def test_tab_group_with_20_urls_passes(tmp_path: Path) -> None:
    urls = "[" + ", ".join(f"https://a.example.invalid/{n}" for n in range(20)) + "]"
    assert len(load_step(tmp_path, tab_group(urls=urls)).urls) == 20


def test_tab_group_colors_are_shared_with_browser_hub() -> None:
    assert browser.TAB_GROUP_COLORS is contracts_browser.TAB_GROUP_COLORS
    assert contracts_browser.TAB_GROUP_COLORS == (
        "grey",
        "blue",
        "red",
        "yellow",
        "green",
        "pink",
        "purple",
        "cyan",
        "orange",
    )


# --- browser.tabs ---


def browser_tabs(tabs: str, extra: str = "") -> str:
    return "browser.tabs: {tabs: " + tabs + extra + "}"


def test_browser_tabs_accepts_urls_and_maps(tmp_path: Path) -> None:
    step = load_step(
        tmp_path,
        browser_tabs(
            "[https://a.example.invalid/, "
            "{url: 'https://b.example.invalid/u/?authuser=ja@example.invalid', "
            "title: ja@example.invalid}, {url: https://c.example.invalid/}]",
            ", continue_on_error: true, timeout_s: 10",
        ),
    )
    assert isinstance(step, BrowserTabsStep)
    assert step.KIND == "browser.tabs"
    assert step.tabs == [
        BrowserTab(url="https://a.example.invalid/"),
        BrowserTab(
            url="https://b.example.invalid/u/?authuser=ja@example.invalid",
            title="ja@example.invalid",
        ),
        BrowserTab(url="https://c.example.invalid/"),
    ]
    assert [tab.title for tab in step.tabs] == [None, "ja@example.invalid", None]
    assert step.continue_on_error is True
    assert step.effective_timeout_s == 10


def test_browser_tabs_default_timeout(tmp_path: Path) -> None:
    step = load_step(tmp_path, browser_tabs("[https://a.example.invalid/]"))
    assert step.effective_timeout_s == DEFAULT_STEP_TIMEOUT_S
    assert step.continue_on_error is False


@pytest.mark.parametrize("tabs", ["[]", "[" + ", ".join(["https://a.example.invalid/"] * 21) + "]"])
def test_bad_browser_tabs_count(tmp_path: Path, tabs: str) -> None:
    message = step_error(tmp_path, browser_tabs(tabs))
    assert "tabs: oczekiwano 1–20 kart" in message
    assert "macros.items.0.steps.0" in message


def test_browser_tabs_with_20_tabs_passes(tmp_path: Path) -> None:
    tabs = "[" + ", ".join(f"https://a.example.invalid/{n}" for n in range(20)) + "]"
    assert len(load_step(tmp_path, browser_tabs(tabs)).tabs) == 20


@pytest.mark.parametrize(
    "url", ["ftp://a.example.invalid/", "javascript:alert(1)", "--renderer-cmd-prefix=x", '""']
)
@pytest.mark.parametrize("as_map", [False, True])
def test_bad_browser_tabs_url(tmp_path: Path, url: str, as_map: bool) -> None:
    item = f"{{url: {url}}}" if as_map else url
    message = step_error(tmp_path, browser_tabs(f"[https://a.example.invalid/, {item}]"))
    assert "url: oczekiwano adresu http(s)" in message
    assert "macros.items.0.steps.0" in message
    assert "tabs.1" in message


@pytest.mark.parametrize("title", ['""', '"' + "a" * 201 + '"', '"a\\nb"', '"a\\u001bb"'])
def test_bad_browser_tabs_title(tmp_path: Path, title: str) -> None:
    message = step_error(
        tmp_path, browser_tabs(f"[{{url: https://a.example.invalid/, title: {title}}}]")
    )
    assert "title: 1–200 drukowalne znaki" in message
    assert "macros.items.0.steps.0" in message


def test_browser_tabs_title_with_200_chars_passes(tmp_path: Path) -> None:
    title = "a" * 200
    step = load_step(
        tmp_path, browser_tabs(f"[{{url: https://a.example.invalid/, title: {title}}}]")
    )
    assert step.tabs[0].title == title


@pytest.mark.parametrize(
    "tabs",
    [
        "[{title: ja@example.invalid}]",
        "[{url: https://a.example.invalid/, nope: 1}]",
        "[1]",
        "[[https://a.example.invalid/]]",
        "https://a.example.invalid/",
    ],
)
def test_bad_browser_tabs_shape(tmp_path: Path, tabs: str) -> None:
    assert "macros.items.0.steps.0" in step_error(tmp_path, browser_tabs(tabs))


def test_browser_tabs_unknown_step_field_is_an_error(tmp_path: Path) -> None:
    message = step_error(tmp_path, browser_tabs("[https://a.example.invalid/]", ", urls: []"))
    assert "urls" in message
    assert "macros.items.0.steps.0" in message


# --- terminal ---


def test_terminal_tabs_bounds(tmp_path: Path) -> None:
    assert "macros.items.0.steps.0" in step_error(tmp_path, "terminal: {tabs: []}")
    ten = ", ".join(["{cwd: /r}"] * 10)
    step = load_step(tmp_path, f"terminal: {{tabs: [{ten}]}}")
    assert len(step.tabs) == 10
    eleven = ", ".join(["{cwd: /r}"] * 11)
    assert "macros.items.0.steps.0" in step_error(tmp_path, f"terminal: {{tabs: [{eleven}]}}")


@pytest.mark.parametrize("cwd", ["relative/dir", '""', ".", '"/r\\0x"', '"/r\\nx"', '"/r\\u001bx"'])
def test_bad_cwd(tmp_path: Path, cwd: str) -> None:
    message = step_error(tmp_path, f"terminal: {{tabs: [{{cwd: {cwd}}}]}}")
    assert "cwd musi być ścieżką bezwzględną" in message
    assert "macros.items.0.steps.0" in message


@pytest.mark.parametrize("command", ['""', '"   "', '"a\\nb"', '"a\\rb"', '"a\\0b"'])
def test_bad_tab_command(tmp_path: Path, command: str) -> None:
    message = step_error(tmp_path, f"terminal: {{tabs: [{{cwd: /r, command: {command}}}]}}")
    assert "command: jedna niepusta linia" in message
    assert "macros.items.0.steps.0" in message


def test_tab_command_is_optional() -> None:
    assert TerminalTab(cwd=Path("/r")).command is None


# --- action ---


@pytest.mark.parametrize(
    "name", ["refresh", "Source.refresh", "source.", ".refresh", "1a.b", "a b.c"]
)
def test_bad_action_name(tmp_path: Path, name: str) -> None:
    message = step_error(tmp_path, f'action: {{name: "{name}"}}')
    assert "niepoprawna nazwa akcji" in message
    assert "macros.items.0.steps.0" in message


def test_good_action_names(tmp_path: Path) -> None:
    for name in ("source.refresh", "branch.open_pr", "a.b.c"):
        assert load_step(tmp_path, f"action: {{name: {name}}}").name == name
    assert load_step(tmp_path, "action: {name: a.b}").params == {}


# --- wait ---


@pytest.mark.parametrize("seconds", ["0", "-1", "300.5"])
def test_bad_wait_seconds(tmp_path: Path, seconds: str) -> None:
    message = step_error(tmp_path, f"wait: {{seconds: {seconds}}}")
    assert "macros.items.0.steps.0" in message
    assert "seconds" in message


def test_wait_300_passes_and_gets_margin(tmp_path: Path) -> None:
    assert load_step(tmp_path, "wait: {seconds: 300}").effective_timeout_s == 305


@pytest.mark.parametrize("timeout", ["2", "1"])
def test_wait_timeout_must_exceed_seconds(tmp_path: Path, timeout: str) -> None:
    message = step_error(tmp_path, f"wait: {{seconds: 2, timeout_s: {timeout}}}")
    assert "timeout_s musi być większy niż seconds" in message
    assert "macros.items.0.steps.0" in message


# --- media ---


@pytest.mark.parametrize(
    "player", ['""', '"a b"', '"1abc"', '"a..b"', '"a."', '".a"', '"a/b"', '"' + "a" * 201 + '"']
)
def test_bad_player(tmp_path: Path, player: str) -> None:
    message = config_error(tmp_path, f"media:\n  player: {player}\n")
    assert "niepoprawna nazwa odtwarzacza MPRIS" in message
    assert "media.player" in message


@pytest.mark.parametrize("player", ["spotify", "vlc", "chromium.instance123", "_x-y", "a" * 200])
def test_good_player(tmp_path: Path, player: str) -> None:
    config = load_config(write(tmp_path, f"media:\n  player: {player}\n"))
    media = config.section(MEDIA_SECTION)
    assert media.bus_name == "org.mpris.MediaPlayer2." + player


# --- standup ---


def standup(**fields: str) -> str:
    base = {"repos": "[/r]", "author_email": "a@example.invalid"}
    base.update(fields)
    return "standup:\n" + "".join(f"  {k}: {v}\n" for k, v in base.items())


@pytest.mark.parametrize("repos", ["[]", "[relative]", "[/r, /r]", "[/r, /r/]", "[~/a, ~/a]"])
def test_bad_repos(tmp_path: Path, repos: str) -> None:
    message = config_error(tmp_path, standup(repos=repos))
    assert "repos: ścieżki bezwzględne, bez powtórzeń" in message
    assert "standup.repos" in message


@pytest.mark.parametrize("email", ["bad", '""', '"a b@c"'])
def test_bad_author_email(tmp_path: Path, email: str) -> None:
    message = config_error(tmp_path, standup(author_email=email))
    assert "niepoprawny adres e-mail" in message
    assert "standup.author_email" in message


@pytest.mark.parametrize("field", ["from_status", "to_status"])
def test_bad_status_name(tmp_path: Path, field: str) -> None:
    message = config_error(tmp_path, standup(**{field: '"  "'}))
    assert "nazwa statusu nie może być pusta" in message
    assert f"standup.{field}" in message


@pytest.mark.parametrize(
    "branches",
    ['[""]', '["a b"]', '["-x"]', '["refs/remotes/origin/main"]', '["origin/\\tmaster"]'],
)
def test_bad_exclude_branches(tmp_path: Path, branches: str) -> None:
    message = config_error(tmp_path, standup(exclude_branches=branches))
    assert "exclude_branches: wzorzec jak origin/master, bez refs/ i spacji" in message
    assert "standup.exclude_branches" in message


def test_empty_exclude_branches_is_allowed(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, standup(exclude_branches="[]")))
    macros = config.section(MACROS_SECTION)
    assert macros.standup is not None
    assert macros.standup.exclude_branches == []


@pytest.mark.parametrize("days", ["[]", "[mon, mon]"])
def test_bad_workdays(tmp_path: Path, days: str) -> None:
    message = config_error(tmp_path, standup(workdays=days))
    assert "workdays: co najmniej jeden dzień, bez powtórzeń" in message
    assert "standup.workdays" in message


def test_unknown_workday_is_an_error(tmp_path: Path) -> None:
    assert "standup.workdays.0" in config_error(tmp_path, standup(workdays="[monday]"))


def test_standup_extra_key_is_an_error(tmp_path: Path) -> None:
    assert "nope" in config_error(tmp_path, standup(nope="1"))


# --- default values ------


def test_config_without_m7_sections() -> None:
    config = Config()
    media = config.section(MEDIA_SECTION)
    macros = config.section(MACROS_SECTION)
    assert media.player == "spotify"
    assert media.bus_name == "org.mpris.MediaPlayer2.spotify"
    assert macros.standup is None
    assert macros.items == []


def test_standup_defaults() -> None:
    first = StandupConfig(repos=[Path("/r")], author_email="a@example.invalid")
    assert first.from_status == "In Dev"
    assert first.to_status == "To Test"
    assert first.exclude_branches == DEFAULT_EXCLUDE_BRANCHES
    assert first.workdays == ["mon", "tue", "wed", "thu", "fri"]
    first.exclude_branches.append("origin/extra")
    first.workdays.append("sat")
    second = StandupConfig(repos=[Path("/r")], author_email="a@example.invalid")
    assert second.exclude_branches == DEFAULT_EXCLUDE_BRANCHES
    assert second.workdays == ["mon", "tue", "wed", "thu", "fri"]


def test_models_are_frozen_and_strict() -> None:
    media = MediaConfig()
    with pytest.raises(ValidationError):
        media.player = "vlc"
    with pytest.raises(ValidationError):
        WaitStep(seconds=1, nope=2)  # type: ignore[call-arg]


def test_steps_can_be_built_directly() -> None:
    assert WaitStep(seconds=1).effective_timeout_s == 6
    assert LaunchStep(argv=["x"]).effective_timeout_s == 30
    assert ActionStep(name="a.b").continue_on_error is False


# --- config.example.yaml ---


def test_example_config_has_m7_sections() -> None:
    config = load_config(REPO / "config.example.yaml")
    media = config.section(MEDIA_SECTION)
    macros = config.section(MACROS_SECTION)
    assert media.player == "spotify"
    assert macros.standup is not None
    assert macros.standup.repos == [Path("/home/user/work/app")]
    assert macros.standup.author_email == "jan.kowalski@example.com"
    assert [macro.id for macro in macros.items] == ["startup", "lock", "jira"]
    startup, lock, jira = macros.items
    assert startup.label == "Startup"
    assert [step.KIND for step in startup.steps] == [
        "browser.tabs",
        "launch",
        "launch",
        "launch",
        "terminal",
    ]
    tabs = startup.steps[0]
    assert isinstance(tabs, BrowserTabsStep)
    assert [(tab.url, tab.title) for tab in tabs.tabs] == [
        ("https://www.facebook.com/messages/", None),
        (
            "https://mail.google.com/mail/u/?authuser=jan.kowalski@example.com",
            "jan.kowalski@example.com",
        ),
        (
            "https://mail.google.com/mail/u/?authuser=jan.prywatny@example.org",
            "jan.prywatny@example.org",
        ),
        ("https://poczta.example.org/", None),
        ("https://web.whatsapp.com/", None),
        ("https://outlook.cloud.microsoft/mail/", None),
        ("https://tasks.google.com/?authuser=jan.kowalski@example.com", None),
    ]
    launches = [step for step in startup.steps if isinstance(step, LaunchStep)]
    assert [step.skip_if_running for step in launches] == ["Discord", "spotify", "cli"]
    assert launches[1].argv == ["spotify", "--audio-api=pulseaudio"]
    assert lock.label == "Zablokuj"
    assert lock.steps == [ActionStep(name="session.lock")]
    assert (startup.icon, startup.color) == ("rocket_launch", "orange")
    assert (lock.icon, lock.color) == ("lock", None)
    assert (jira.label, jira.icon, jira.color) == ("Jira", "confirmation_number", "blue")
    assert [step.KIND for step in jira.steps] == ["browser.tabs"]
    (jira_tabs,) = jira.steps
    assert isinstance(jira_tabs, BrowserTabsStep)
    assert [(tab.url, tab.title) for tab in jira_tabs.tabs] == [
        ("https://demo.atlassian.net/jira/your-work", None)
    ]
    assert macros.board == MacroBoardConfig(favorites=["startup", "lock", "standup"])


# --- macro board: icons, colors, favorites ---


def board_yaml(favorites: str, *, macros: tuple[str, ...] = ("startup",)) -> str:
    text = f"macro_board:\n  favorites: {favorites}\n"
    if macros:
        text += "macros:\n"
    for macro_id in macros:
        text += f"  - id: {macro_id}\n    label: M\n    steps:\n      - wait: {{seconds: 1}}\n"
    return text


def look_yaml(line: str) -> str:
    return macro_yaml("wait: {seconds: 1}").replace("    label: M\n", f"    label: M\n    {line}\n")


def look_error(tmp_path: Path, line: str) -> str:
    return config_error(tmp_path, look_yaml(line))


def test_bad_icon_lists_allowed_names(tmp_path: Path) -> None:
    message = look_error(tmp_path, "icon: banana")
    assert f"nieznana ikona banana; dozwolone: {', '.join(MACRO_ICONS)}" in message
    assert "macros.items.0.icon" in message


def test_bad_color_lists_allowed_names(tmp_path: Path) -> None:
    message = look_error(tmp_path, "color: navy")
    assert f"nieznany kolor navy; dozwolone: {', '.join(MACRO_COLORS)}" in message
    assert "macros.items.0.color" in message


def test_every_icon_and_color_passes(tmp_path: Path) -> None:
    for icon in MACRO_ICONS:
        config = load_config(write(tmp_path, look_yaml(f"icon: {icon}")))
        macros = config.section(MACROS_SECTION)
        assert macros.items[0].icon == icon
    for color in MACRO_COLORS:
        config = load_config(write(tmp_path, look_yaml(f"color: {color}")))
        assert macros_of(config).items[0].color == color


def test_look_defaults_to_none(tmp_path: Path) -> None:
    macro = macros_of(load_config(write(tmp_path, macro_yaml("wait: {seconds: 1}")))).items[0]
    assert (macro.icon, macro.color) == (None, None)


def test_too_many_favorites(tmp_path: Path) -> None:
    message = config_error(tmp_path, board_yaml("[a, b, c, d]", macros=("a", "b", "c", "d")))
    assert "macros.board.favorites" in message
    assert f"at most {FAVORITES_MAX} items" in message


def test_duplicate_favorite(tmp_path: Path) -> None:
    message = config_error(tmp_path, board_yaml("[startup, startup]"))
    assert "macros.board.favorites: id startup powtarza się" in message


def test_unknown_favorite(tmp_path: Path) -> None:
    message = config_error(tmp_path, board_yaml("[startup, nie-ma]"))
    assert "macros.board.favorites: nieznane makro nie-ma" in message


def test_builtin_favorite_needs_no_section(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, board_yaml("[standup, startup]")))
    macros = config.section(MACROS_SECTION)
    assert macros.board == MacroBoardConfig(favorites=["standup", "startup"])


def test_builtin_favorite_branch_open_ticket(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, board_yaml("[branch.open_ticket]", macros=())))
    macros = config.section(MACROS_SECTION)
    assert macros.board is not None
    assert macros.board.favorites == ["branch.open_ticket"]


def test_empty_favorites_pass(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, board_yaml("[]", macros=())))
    macros = config.section(MACROS_SECTION)
    assert macros.board == MacroBoardConfig(favorites=[])


def test_macro_board_defaults(tmp_path: Path) -> None:
    assert macros_of(load_config(write(tmp_path, ""))).board is None
    assert MacroBoardConfig().favorites == []
    config = load_config(write(tmp_path, "macro_board: {}\n"))
    macros = config.section(MACROS_SECTION)
    assert macros.board == MacroBoardConfig()
