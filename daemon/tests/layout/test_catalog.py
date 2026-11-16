"""The widget catalog: the table of widget types and what the layout config checks against it."""

from typing import Any, Literal

import pytest

from zerknij.catalog import TopicCatalog, full_catalog
from zerknij.config import validate_config_raw
from zerknij.core.model import FieldError, Strict
from zerknij.core.modules import DefaultPlacement, WidgetSpec
from zerknij.layout.config import GRID_COLS, GRID_ROWS
from zerknij.layout.core_widgets import CORE_WIDGETS, TOPIC_MAX
from zerknij.modules.macros import MACRO_LOOK
from zerknij.settings.layout_editor import OptionChoices, widget_options

ICON = MACRO_LOOK.icons[0]

# type -> (min size, max size, option names)
TABLE: dict[str, tuple[tuple[int, int], tuple[int, int], tuple[str, ...]]] = {
    "meeting_next": ((3, 2), (6, 2), ()),
    "meetings_today": ((3, 2), (6, 4), ()),
    "weather_now": ((3, 2), (6, 4), ()),
    "weather_hours": ((3, 2), (6, 2), ()),
    "mail": ((3, 2), (6, 4), ()),
    "chats": ((3, 2), (6, 4), ()),
    "messenger": ((3, 1), (6, 4), ("app",)),
    "jira": ((2, 3), (6, 4), ()),
    "bitbucket": ((2, 3), (6, 4), ()),
    "tasks": ((2, 3), (6, 4), ()),
    "agent_usage": ((3, 2), (6, 4), ("agent",)),
    "agent_sessions": ((3, 2), (6, 4), ("agent",)),
    "cpu": ((2, 2), (6, 4), ()),
    "memory": ((2, 2), (6, 4), ()),
    "temperature": ((2, 2), (6, 4), ()),
    "network": ((2, 2), (6, 4), ()),
    "disk": ((2, 1), (6, 1), ()),
    "processes": ((2, 3), (3, 4), ()),
    "player": ((4, 3), (6, 4), ()),
    "mic": ((2, 1), (6, 1), ()),
    "macros": ((2, 2), (6, 4), ()),
    "list": ((2, 2), (6, 4), ("topic",)),
    "value": ((1, 1), (3, 2), ("topic",)),
    "counter": ((1, 1), (2, 2), ("topic",)),
}

DEFAULTS: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "start": [
        ("meeting_next", {}),
        ("meetings_today", {}),
        ("weather_now", {}),
    ],
    "comm": [
        ("mail", {}),
        ("chats", {}),
        ("messenger", {"app": "messenger"}),
        ("messenger", {"app": "whatsapp"}),
    ],
    "work": [("jira", {}), ("bitbucket", {}), ("tasks", {})],
    "agents": [
        ("agent_usage", {"agent": "claude"}),
        ("agent_sessions", {"agent": "claude"}),
        ("agent_usage", {"agent": "codex"}),
        ("agent_sessions", {"agent": "codex"}),
    ],
    "system": [
        ("cpu", {}),
        ("memory", {}),
        ("temperature", {}),
        ("network", {}),
        ("disk", {}),
        ("processes", {}),
    ],
    "music": [("player", {}), ("mic", {})],
    "macros": [("macros", {})],
}


def spec(type_: str = "x", **fields: Any) -> WidgetSpec:
    return WidgetSpec(
        type_,
        fields.pop("topics", lambda options: ()),
        fields.pop("min_size", (1, 1)),
        fields.pop("max_size", (2, 2)),
        **fields,
    )


def option_names(widget: WidgetSpec) -> tuple[str, ...]:
    return tuple(widget.options.model_fields) if widget.options else ()


def test_catalog_has_every_widget_of_the_table() -> None:
    widgets = full_catalog().widgets
    assert set(widgets) == set(TABLE)
    for type_, (low, high, options) in TABLE.items():
        widget = widgets[type_]
        assert widget.type == type_
        assert (widget.min_size, widget.max_size) == (low, high), type_
        assert option_names(widget) == options, type_
        assert 1 <= low[0] <= high[0] <= GRID_COLS
        assert 1 <= low[1] <= high[1] <= GRID_ROWS


def test_core_widgets_are_the_cross_module_and_generic_ones() -> None:
    assert [widget.type for widget in CORE_WIDGETS] == [
        "chats",
        "agent_usage",
        "agent_sessions",
        "list",
        "value",
        "counter",
    ]


def test_default_placements_follow_the_table() -> None:
    placed: dict[str, list[tuple[int, str, dict[str, Any]]]] = {}
    for widget in full_catalog().widgets.values():
        for default in widget.defaults:
            placed.setdefault(default.screen, []).append(
                (default.order, widget.type, dict(default.options))
            )
    assert {
        screen: [(type_, options) for _, type_, options in sorted(entries, key=lambda e: e[0])]
        for screen, entries in placed.items()
    } == DEFAULTS
    for entries in placed.values():
        orders = sorted(order for order, _, _ in entries)
        assert orders == list(range(len(orders)))
    # Generic widgets have no defaults.
    for type_ in ("list", "value", "counter"):
        assert full_catalog().widgets[type_].defaults == ()


def test_widget_declared_twice_fails() -> None:
    with pytest.raises(ValueError, match="widget 'x' declared twice"):
        TopicCatalog.build((spec("x"), spec("x")))
    with pytest.raises(ValueError, match="declared twice"):
        TopicCatalog.build(CORE_WIDGETS, (spec("list"),))


def test_widget_spec_rejects_an_empty_size_range() -> None:
    with pytest.raises(ValueError, match="min_size"):
        spec(min_size=(3, 1), max_size=(2, 1))


def test_topics_follow_options() -> None:
    widgets = full_catalog().widgets
    assert widgets["agent_usage"].topics({"agent": "claude"}) == ("claude_usage",)
    assert widgets["agent_usage"].topics({"agent": "codex"}) == ("codex_usage",)
    assert widgets["agent_sessions"].topics({"agent": "claude"}) == ("claude_sessions",)
    assert widgets["agent_sessions"].topics({"agent": "codex"}) == ("codex_sessions",)
    assert widgets["messenger"].topics({"app": "whatsapp"}) == ("messengers",)
    assert widgets["chats"].topics({}) == ("chat", "discord")
    assert widgets["cpu"].topics({}) == ("system",)
    assert widgets["meeting_next"].topics({}) == ("calendar",)
    assert widgets["list"].topics({"topic": "jira"}) == ("view.jira.list",)
    assert widgets["value"].topics({"topic": "weather"}) == ("view.weather.value",)
    assert widgets["counter"].topics({"topic": "mail"}) == ("view.mail.counter",)


def layout(*widgets: dict[str, Any]) -> dict[str, Any]:
    return {"bar": [], "screens": [{"name": "A", "icon": ICON, "widgets": list(widgets)}]}


def widget(type_: str, size: tuple[int, int], **options: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"type": type_, "at": [0, 0], "size": list(size)}
    if options:
        entry["options"] = options
    return entry


def errors_of(*widgets: dict[str, Any]) -> list[FieldError]:
    config, errors = validate_config_raw({"version": 2, "layout": layout(*widgets)})
    assert (config is None) == bool(errors)
    return errors


WIDGET_AT = ("layout", "screens", 0, "widgets", 0)


def test_known_types_pass_with_valid_size_and_options() -> None:
    assert errors_of(widget("messenger", (3, 2), app="whatsapp")) == []
    assert errors_of(widget("messenger", (3, 1), app="messenger")) == []
    assert errors_of(widget("list", (2, 2), topic="jira")) == []
    assert errors_of(widget("cpu", (2, 2))) == []
    assert errors_of(widget("unknown_type", (1, 1), anything=1)) == []


@pytest.mark.parametrize(
    ("type_", "size", "options"),
    [
        ("weather_now", (2, 2), {}),  # too narrow
        ("weather_now", (3, 1), {}),  # too low
        ("disk", (2, 2), {}),  # too high
        ("meeting_next", (3, 3), {}),  # too high
        ("processes", (4, 3), {}),  # too wide
        ("value", (4, 1), {"topic": "mail"}),
        ("counter", (3, 1), {"topic": "mail"}),
        ("player", (3, 3), {}),
    ],
)
def test_size_below_min_and_above_max(
    type_: str, size: tuple[int, int], options: dict[str, Any]
) -> None:
    errors = errors_of(widget(type_, size, **options))
    assert [(error.path, error.code) for error in errors] == [
        ((*WIDGET_AT, "size"), "core.error.layout_size")
    ]
    low, high = TABLE[type_][:2]
    assert errors[0].params == {
        "type": type_,
        "size": f"{size[0]}×{size[1]}",
        "min": f"{low[0]}×{low[1]}",
        "max": f"{high[0]}×{high[1]}",
    }


def test_size_at_the_limits_passes() -> None:
    for type_, (low, high, options) in TABLE.items():
        extra = {"topic": "mail"} if options == ("topic",) else {}
        if options == ("agent",):
            extra = {"agent": "claude"}
        if options == ("app",):
            extra = {"app": "messenger"}
        assert errors_of(widget(type_, low, **extra)) == [], type_
        assert errors_of(widget(type_, high, **extra)) == [], type_


@pytest.mark.parametrize(
    ("type_", "options", "path", "code"),
    [
        ("messenger", {"app": "signal"}, ("options", "app"), "literal_error"),
        ("messenger", {}, ("options", "app"), "missing"),
        ("agent_usage", {"agent": "gpt"}, ("options", "agent"), "literal_error"),
        ("agent_sessions", {}, ("options", "agent"), "missing"),
        ("list", {"topic": ""}, ("options", "topic"), "string_too_short"),
        ("list", {"topic": "t" * 41}, ("options", "topic"), "string_too_long"),
        ("list", {"topic": 3}, ("options", "topic"), "string_type"),
        ("list", {}, ("options", "topic"), "missing"),
        ("value", {"topic": "a", "x": 1}, ("options", "x"), "extra_forbidden"),
    ],
)
def test_bad_option_value(
    type_: str, options: dict[str, Any], path: tuple[str, ...], code: str
) -> None:
    size = TABLE[type_][0]
    errors = errors_of(widget(type_, size, **options))
    assert [(error.path, error.code) for error in errors] == [((*WIDGET_AT, *path), code)]


def test_topic_option_fits_the_display() -> None:
    """The display keeps topic names in 64-byte slots: `view.<topic>.counter` must fit."""
    topic = "t" * TOPIC_MAX
    assert errors_of(widget("counter", (1, 1), topic=topic)) == []
    longest = full_catalog().widgets["counter"].topics({"topic": topic})[0]
    assert len(longest.encode()) <= 56


def test_option_on_type_without_options() -> None:
    errors = errors_of(widget("cpu", (2, 2), mode="x"))
    assert [(error.path, error.code) for error in errors] == [
        ((*WIDGET_AT, "options", "mode"), "extra_forbidden")
    ]


def test_wrong_size_and_bad_options_are_both_reported() -> None:
    errors = errors_of(widget("messenger", (1, 1), app="signal"))
    assert {error.code for error in errors} == {"core.error.layout_size", "literal_error"}


def test_a_default_placement_is_data() -> None:
    placement = DefaultPlacement("start", 0)
    assert placement.options == {}


# type -> icon (layout editor plan, "Widget icons and names")
ICONS: dict[str, str] = {
    "meeting_next": "event",
    "meetings_today": "calendar_month",
    "tasks": "task_alt",
    "weather_now": "cloud",
    "weather_hours": "schedule",
    "mail": "mail",
    "chats": "forum",
    "messenger": "chat",
    "jira": "confirmation_number",
    "bitbucket": "merge",
    "agent_usage": "monitoring",
    "agent_sessions": "smart_toy",
    "cpu": "memory",
    "memory": "database",
    "temperature": "monitoring",
    "network": "language",
    "disk": "folder",
    "processes": "terminal",
    "player": "music_note",
    "mic": "mic",
    "macros": "bolt",
    "list": "description",
    "value": "star",
    "counter": "receipt_long",
}


def test_widget_icons_are_macro_icons() -> None:
    widgets = full_catalog().widgets
    assert {type_: widget.icon for type_, widget in widgets.items()} == ICONS
    assert all(widget.icon in MACRO_LOOK.icons for widget in widgets.values())
    # The default for a widget that names none (the module template's case).
    assert spec().icon == "dashboard"
    assert "dashboard" in MACRO_LOOK.icons


class _CountOptions(Strict):
    count: int


class _TopicOptions(Strict):
    topic: str


class _MixedOptions(Strict):
    mode: Literal["a", 1]


def test_every_widget_option_is_enumerable() -> None:
    """The editor lists every option's values: a `Literal` of strings, or the generic widgets'
    `topic` (the topics with that view); any other option is a build error."""
    found = {
        type_: widget_options(widget)
        for type_, widget in full_catalog().widgets.items()
        if widget.options is not None
    }
    assert found == {
        "messenger": (OptionChoices("app", ("messenger", "whatsapp")),),
        "agent_usage": (OptionChoices("agent", ("claude", "codex")),),
        "agent_sessions": (OptionChoices("agent", ("claude", "codex")),),
        "list": (OptionChoices("topic", None),),
        "value": (OptionChoices("topic", None),),
        "counter": (OptionChoices("topic", None),),
    }
    assert widget_options(spec("cpu_like")) == ()
    for type_, options in (
        ("x", _CountOptions),
        ("x", _MixedOptions),
        ("x", _TopicOptions),  # `topic` lists topics only for list, value and counter
    ):
        with pytest.raises(ValueError, match="cannot be listed"):
            widget_options(spec(type_, options=options))
