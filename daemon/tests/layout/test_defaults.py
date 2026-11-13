"""The default layout: today's screens composed from the enabled topics (spec §5)."""

import dataclasses
import itertools
from collections.abc import Callable, Iterable
from typing import Any

import pytest

from zerknij.catalog import TopicCatalog, full_catalog
from zerknij.core.modules import DefaultPlacement, WidgetSpec, fixed_topics
from zerknij.layout import config as layout_config
from zerknij.layout.config import BarCounter, LayoutConfig
from zerknij.layout.defaults import DEFAULT_SCREENS, default_layout
from zerknij.modules.macros import MACRO_LOOK

CATALOG = full_catalog()
ALL_TOPICS = frozenset(CATALOG.topics)

Widget = tuple[str, dict[str, Any], tuple[int, int], tuple[int, int]]

START: list[Widget] = [
    ("meeting_next", {}, (0, 0), (3, 2)),
    ("meetings_today", {}, (0, 2), (3, 2)),
    ("weather_now", {}, (3, 0), (3, 2)),
    ("weather_hours", {}, (3, 2), (3, 2)),
]
COMM: list[Widget] = [
    ("mail", {}, (0, 0), (3, 2)),
    ("chats", {}, (3, 0), (3, 2)),
    ("messenger", {"app": "messenger"}, (0, 2), (3, 2)),
    ("messenger", {"app": "whatsapp"}, (3, 2), (3, 2)),
]
WORK: list[Widget] = [
    ("jira", {}, (0, 0), (2, 4)),
    ("bitbucket", {}, (2, 0), (2, 4)),
    ("tasks", {}, (4, 0), (2, 4)),
]
AGENTS: list[Widget] = [
    ("agent_usage", {"agent": "claude"}, (0, 0), (3, 2)),
    ("agent_sessions", {"agent": "claude"}, (3, 0), (3, 2)),
    ("agent_usage", {"agent": "codex"}, (0, 2), (3, 2)),
    ("agent_sessions", {"agent": "codex"}, (3, 2), (3, 2)),
]
SYSTEM: list[Widget] = [
    ("cpu", {}, (0, 0), (2, 2)),
    ("memory", {}, (2, 0), (2, 2)),
    ("temperature", {}, (0, 2), (2, 2)),
    ("network", {}, (2, 2), (2, 2)),
    ("disk", {}, (4, 0), (2, 1)),
    ("processes", {}, (4, 1), (2, 3)),
]
MUSIC: list[Widget] = [
    ("player", {}, (0, 0), (6, 3)),
    ("mic", {}, (0, 3), (6, 1)),
]
MACROS: list[Widget] = [("macros", {}, (0, 0), (6, 4))]

TODAY: list[tuple[str, str, str, list[Widget]]] = [
    ("Start", "schedule", "orange", START),
    ("Komunikacja", "forum", "green", COMM),
    ("Praca", "confirmation_number", "blue", WORK),
    ("Agenci", "smart_toy", "orange", AGENTS),
    ("Komputer", "memory", "blue", SYSTEM),
    ("Muzyka", "music_note", "green", MUSIC),
    ("Makra", "bolt", "pink", MACROS),
]


def enabled_only(topics: Iterable[str]) -> Callable[[str], bool]:
    allowed = frozenset(topics)
    return lambda name: name in allowed


def everything_but(*topics: str) -> Callable[[str], bool]:
    return enabled_only(ALL_TOPICS - set(topics))


def screens(layout: LayoutConfig) -> list[tuple[str, str, str | None, list[Widget]]]:
    return [
        (
            screen.name,
            screen.icon,
            screen.color,
            [(w.type, dict(w.options), w.at, w.size) for w in screen.widgets],
        )
        for screen in layout.screens
    ]


def names(layout: LayoutConfig) -> list[str]:
    return [screen.name for screen in layout.screens]


def screen(layout: LayoutConfig, name: str) -> list[Widget]:
    return next(widgets for title, _, _, widgets in screens(layout) if title == name)


def test_default_everything_on_is_todays_screens() -> None:
    layout = default_layout(CATALOG, enabled_only(ALL_TOPICS))
    assert screens(layout) == TODAY
    assert layout.bar == ["mail", "chats", "messengers", "jira", "bitbucket"]


def test_default_without_google() -> None:
    layout = default_layout(CATALOG, everything_but("calendar", "tasks", "chat"))
    # Start keeps the two weather widgets: template 2, weather_hours clamped to its 2 rows.
    assert screen(layout, "Start") == [
        ("weather_now", {}, (0, 0), (3, 4)),
        ("weather_hours", {}, (3, 0), (3, 2)),
    ]
    # Discord still feeds `chats`, so Komunikacja is whole.
    assert screen(layout, "Komunikacja") == COMM
    assert screen(layout, "Praca") == [
        ("jira", {}, (0, 0), (3, 4)),
        ("bitbucket", {}, (3, 0), (3, 4)),
    ]
    assert layout.bar == ["mail", "chats", "messengers", "jira", "bitbucket"]


def test_default_without_atlassian() -> None:
    layout = default_layout(CATALOG, everything_but("jira", "bitbucket"))
    assert screen(layout, "Praca") == [("tasks", {}, (0, 0), (6, 4))]
    assert layout.bar == ["mail", "chats", "messengers"]


def test_default_one_agent() -> None:
    layout = default_layout(CATALOG, everything_but("codex_usage", "codex_sessions"))
    assert screen(layout, "Agenci") == [
        ("agent_usage", {"agent": "claude"}, (0, 0), (3, 4)),
        ("agent_sessions", {"agent": "claude"}, (3, 0), (3, 4)),
    ]
    layout = default_layout(CATALOG, everything_but("claude_usage", "claude_sessions"))
    assert screen(layout, "Agenci") == [
        ("agent_usage", {"agent": "codex"}, (0, 0), (3, 4)),
        ("agent_sessions", {"agent": "codex"}, (3, 0), (3, 4)),
    ]
    no_agents = everything_but("claude_usage", "claude_sessions", "codex_usage", "codex_sessions")
    assert "Agenci" not in names(default_layout(CATALOG, no_agents))


def test_default_only_system_and_media() -> None:
    # The microphone is the only media widget left: one widget, 6x4 clamped to its 6x1.
    layout = default_layout(CATALOG, enabled_only({"system", "mic"}))
    assert screens(layout) == [
        ("Komputer", "memory", "blue", SYSTEM),
        ("Muzyka", "music_note", "green", [("mic", {}, (0, 0), (6, 1))]),
    ]
    assert layout.bar == []
    layout = default_layout(CATALOG, enabled_only({"system", "media"}))
    assert screen(layout, "Muzyka") == [("player", {}, (0, 0), (6, 4))]


def test_default_drops_empty_screens() -> None:
    layout = default_layout(CATALOG, enabled_only({"macros", "discord"}))
    assert screens(layout) == [
        ("Komunikacja", "forum", "green", [("chats", {}, (0, 0), (6, 4))]),
        ("Makra", "bolt", "pink", MACROS),
    ]
    assert layout.bar == ["chats"]
    assert default_layout(CATALOG, enabled_only(())).screens == []


def test_default_template_respects_minimum_sizes() -> None:
    # Three 2x4 columns are narrower than the 3x2 minimum: the 4-slot template, last slot empty.
    layout = default_layout(CATALOG, everything_but("mail"))
    assert screen(layout, "Komunikacja") == [
        ("chats", {}, (0, 0), (3, 2)),
        ("messenger", {"app": "messenger"}, (3, 0), (3, 2)),
        ("messenger", {"app": "whatsapp"}, (0, 2), (3, 2)),
    ]


def test_default_falls_back_to_full_arrangement_positions() -> None:
    # 3x3 at least fits neither 2x4 columns nor 3x2 quarters.
    catalog = TopicCatalog.build(
        WidgetSpec(
            name, fixed_topics(name), (3, 3), (6, 4), defaults=(DefaultPlacement("comm", order),)
        )
        for order, name in enumerate(("w0", "w1", "w2", "w3"))
    )
    layout = default_layout(catalog, enabled_only({"w0", "w1", "w3"}))
    assert screen(layout, "Komunikacja") == [
        ("w0", {}, (0, 0), (3, 2)),
        ("w1", {}, (3, 0), (3, 2)),
        ("w3", {}, (3, 2), (3, 2)),
    ]


def test_default_screens_match_the_catalog() -> None:
    placed = {
        (placement.screen, placement.order)
        for spec in CATALOG.widgets.values()
        for placement in spec.defaults
    }
    expected = {
        (default.id, order)
        for default in DEFAULT_SCREENS
        for order in range(len(default.arrangement))
    }
    assert placed == expected


def test_default_placement_options_are_valid() -> None:
    for spec in CATALOG.widgets.values():
        for placement in spec.defaults:
            if spec.options is None:
                assert dict(placement.options) == {}, spec.type
            else:
                spec.options.model_validate(dict(placement.options))


@pytest.fixture
def memory_icon(monkeypatch: pytest.MonkeyPatch) -> None:
    """`memory` (the Komputer tab) joins the icon vocabulary with the protocol contract (D6)."""
    assert {icon for _, icon, _, _ in TODAY} - set(MACRO_LOOK.icons) <= {"memory"}
    if "memory" not in MACRO_LOOK.icons:
        look = dataclasses.replace(MACRO_LOOK, icons=(*MACRO_LOOK.icons, "memory"))
        monkeypatch.setattr(layout_config, "MACRO_LOOK", look)


@pytest.mark.usefixtures("memory_icon")
def test_default_arrangements_pass_validation() -> None:
    layout = default_layout(CATALOG, enabled_only(ALL_TOPICS))
    validated = LayoutConfig.model_validate(layout.model_dump())
    assert screens(validated) == TODAY


@pytest.mark.usefixtures("memory_icon")
def test_every_composed_default_passes_validation() -> None:
    # Every topic used by a default widget alone, and everything but any one or two of them.
    used = sorted(
        {
            topic
            for spec in CATALOG.widgets.values()
            for placement in spec.defaults
            for topic in spec.topics(dict(placement.options))
        }
    )
    subsets = [{topic} for topic in used] + [
        ALL_TOPICS - set(off) for off in itertools.combinations(used, 2)
    ]
    subsets += [ALL_TOPICS - {topic} for topic in used]
    for subset in subsets:
        layout = default_layout(CATALOG, enabled_only(subset))
        if not layout.screens:
            continue
        LayoutConfig.model_validate(layout.model_dump())


def test_widget_topics_exist_in_the_catalog() -> None:
    for spec in CATALOG.widgets.values():
        if spec.options is None:
            samples: list[dict[str, Any]] = [{}]
        else:
            samples = [dict(placement.options) for placement in spec.defaults]
        for options in samples:
            for topic in spec.topics(options):
                assert topic in CATALOG.topics, (spec.type, topic)


def test_default_bar_is_typed_counters() -> None:
    layout = default_layout(CATALOG, enabled_only({"chat", "jira"}))
    assert layout.bar == ["chats", "jira"]
    assert not any(isinstance(entry, BarCounter) for entry in layout.bar)
