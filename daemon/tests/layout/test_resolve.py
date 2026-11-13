"""Resolving a layout into the `layout` topic's data: availability, bar targets and topics."""

from collections.abc import Callable, Iterable
from typing import Any

from zerknij.catalog import full_catalog
from zerknij.layout.config import BarCounter, LayoutConfig, ScreenConfig, WidgetConfig
from zerknij.layout.defaults import default_layout
from zerknij.layout.model import LayoutBarEntry, LayoutData, LayoutWidget
from zerknij.layout.resolve import resolve

CATALOG = full_catalog()
ALL_TOPICS = frozenset(CATALOG.topics)
ALWAYS = {"session", "clock", "health", "layout"}


def member(topics: Iterable[str]) -> Callable[[str], bool]:
    allowed = frozenset(topics)
    return lambda name: name in allowed


def widget(type_: str, at: tuple[int, int], size: tuple[int, int], **options: Any) -> WidgetConfig:
    return WidgetConfig.model_construct(type=type_, at=at, size=size, options=options)


def layout(*screens: list[WidgetConfig], bar: list[str | BarCounter] | None = None) -> LayoutConfig:
    return LayoutConfig.model_construct(
        bar=bar or [],
        screens=[
            ScreenConfig.model_construct(name=f"S{i}", icon="bolt", color=None, widgets=widgets)
            for i, widgets in enumerate(screens)
        ],
    )


def resolved(
    config: LayoutConfig | None,
    enabled: Iterable[str] = ALL_TOPICS,
    registered: Iterable[str] = ALL_TOPICS,
) -> LayoutData:
    return resolve(config, CATALOG, member(enabled), member(registered))


def test_none_is_the_default_layout() -> None:
    data = resolved(None)
    default = default_layout(CATALOG, member(ALL_TOPICS))
    assert data.version == 1
    assert (data.grid.cols, data.grid.rows) == (6, 4)
    assert [(s.name, s.icon, s.color) for s in data.screens] == [
        (s.name, s.icon, s.color) for s in default.screens
    ]
    assert [
        [(w.type, w.options, w.at, w.size, w.available) for w in s.widgets] for s in data.screens
    ] == [[(w.type, w.options, w.at, w.size, True) for w in s.widgets] for s in default.screens]
    assert data.bar == [
        LayoutBarEntry(kind="mail", topic="mail", screen=1),
        LayoutBarEntry(kind="chats", topic="chat", screen=1),
        LayoutBarEntry(kind="messengers", topic="messengers", screen=1),
        LayoutBarEntry(kind="jira", topic="jira", screen=2),
        LayoutBarEntry(kind="bitbucket", topic="bitbucket", screen=2),
    ]
    assert data.macros_screen == 6


def test_resolve_unknown_type() -> None:
    data = resolved(layout([widget("hologram", (0, 0), (2, 2), depth=3)]))
    assert data.screens[0].widgets == [
        LayoutWidget(
            type="hologram",
            at=(0, 0),
            size=(2, 2),
            options={"depth": 3},
            topics=[],
            available=False,
            reason="unknown_type",
        )
    ]


def test_resolve_module_off_keeps_widget() -> None:
    config = layout([widget("jira", (0, 0), (3, 4)), widget("tasks", (3, 0), (3, 4))])
    data = resolved(config, enabled=ALL_TOPICS - {"jira"})
    jira, tasks = data.screens[0].widgets
    assert (jira.topics, jira.available, jira.reason) == (["jira"], False, "module_off")
    assert (tasks.topics, tasks.available, tasks.reason) == (["tasks"], True, None)
    # A topic no module declares is off too.
    data = resolved(config, registered=ALL_TOPICS - {"tasks"})
    assert data.screens[0].widgets[1].reason == "module_off"
    # One topic of several is enough.
    data = resolved(layout([widget("chats", (0, 0), (3, 2))]), enabled=ALL_TOPICS - {"chat"})
    chats = data.screens[0].widgets[0]
    assert (chats.topics, chats.available) == (["chat", "discord"], True)
    assert data.topics == ["discord", "mic", "weather"]


def test_resolve_generic_without_view() -> None:
    config = layout(
        [
            widget("value", (0, 0), (2, 2), topic="weather"),
            widget("list", (2, 0), (2, 2), topic="x"),
        ]
    )
    with_view = ALL_TOPICS | {"view.weather.value"}
    data = resolved(config, enabled=with_view, registered=with_view)
    value, listed = data.screens[0].widgets
    assert (value.topics, value.available, value.reason) == (["view.weather.value"], True, None)
    assert (listed.topics, listed.available, listed.reason) == (
        ["view.x.list"],
        False,
        "module_off",
    )
    without_view = ALL_TOPICS - {"view.weather.value"}
    data = resolved(config, enabled=without_view, registered=without_view)
    assert data.screens[0].widgets[0].reason == "module_off"


def test_bar_screen_targets() -> None:
    config = layout(
        [widget("tasks", (0, 0), (2, 4)), widget("jira", (2, 0), (2, 4))],
        [widget("mail", (0, 0), (3, 2)), widget("chats", (3, 0), (3, 2))],
        [widget("jira", (0, 0), (6, 4)), widget("value", (0, 0), (2, 2), topic="weather")],
        bar=[
            "jira",
            "chats",
            "mail",
            "messengers",
            BarCounter(counter="weather"),
            BarCounter(counter="tasks"),
        ],
    )
    views = {"view.weather.counter", "view.weather.value", "view.tasks.counter"}
    topics = ALL_TOPICS | views
    data = resolved(config, enabled=topics - {"jira", "discord"}, registered=topics)
    assert data.bar == [
        # `jira` is off: its entry is dropped, and its widgets are no target.
        LayoutBarEntry(kind="chats", topic="chat", screen=1),
        LayoutBarEntry(kind="mail", topic="mail", screen=1),
        LayoutBarEntry(kind="messengers", topic="messengers", screen=None),
        LayoutBarEntry(kind="counter", topic="view.weather.counter", screen=2),
        LayoutBarEntry(kind="counter", topic="view.tasks.counter", screen=0),
    ]
    # A module's counter without its view is dropped.
    data = resolved(config, registered=ALL_TOPICS)
    assert [entry.kind for entry in data.bar] == ["jira", "chats", "mail", "messengers"]


def test_macros_screen() -> None:
    config = layout(
        [widget("mail", (0, 0), (3, 2))],
        [widget("macros", (0, 0), (2, 2))],
        [widget("macros", (0, 0), (6, 4))],
    )
    assert resolved(config).macros_screen == 1
    assert resolved(config, enabled=ALL_TOPICS - {"macros"}).macros_screen is None
    assert resolved(layout([widget("mail", (0, 0), (3, 2))])).macros_screen is None


def test_topics_list() -> None:
    config = layout(
        [
            widget("chats", (0, 0), (3, 2)),
            widget("agent_usage", (3, 0), (3, 2), agent="codex"),
            widget("jira", (0, 2), (3, 2)),
            widget("hologram", (3, 2), (1, 1)),
        ],
        [widget("mail", (0, 0), (3, 2)), widget("counter", (3, 0), (1, 1), topic="tasks")],
        bar=["bitbucket", "chats", BarCounter(counter="calendar")],
    )
    views = {"view.tasks.counter", "view.calendar.counter"}
    topics = ALL_TOPICS | views | ALWAYS
    data = resolved(config, enabled=topics - {"jira", "discord"}, registered=topics)
    assert data.topics == [
        "bitbucket",
        "chat",
        "codex_usage",
        "mail",
        "mic",
        "view.calendar.counter",
        "view.tasks.counter",
        "weather",
    ]
    # The fixed bar's topics only when they are on.
    assert "mic" not in resolved(config, enabled=ALL_TOPICS - {"mic"}).topics
    default = resolved(None, enabled=topics, registered=topics)
    # The default layout has no generic widgets, so it needs no view topics.
    assert set(default.topics) == {t for t in ALL_TOPICS - ALWAYS if not t.startswith("view.")}
    assert not set(default.topics) & ALWAYS
