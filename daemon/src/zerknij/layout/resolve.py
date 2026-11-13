"""Resolving a layout into the data of the `layout` topic (spec §7, plan notes 2 and 4).

A widget is available when at least one of its topics is registered and enabled; a bar entry
whose topics are all off is dropped. The display gets, per bar entry and for the macros button,
the screen a tap shows, and the list of topics to subscribe to.
"""

from collections.abc import Callable, Iterable
from typing import cast

from zerknij.catalog import TopicCatalog
from zerknij.layout.config import BarCounter, LayoutConfig, WidgetConfig
from zerknij.layout.defaults import BAR_TOPICS, default_layout
from zerknij.layout.model import (
    BarKind,
    LayoutBarEntry,
    LayoutData,
    LayoutScreen,
    LayoutWidget,
    UnavailableReason,
)

__all__ = ["ALWAYS_SUBSCRIBED", "FIXED_BAR_TOPICS", "resolve"]

# Topics of the top bar's fixed part (weather and the microphone).
FIXED_BAR_TOPICS = ("weather", "mic")
# Topics the display always subscribes to, so never listed in `LayoutData.topics`.
ALWAYS_SUBSCRIBED = frozenset({"session", "clock", "health", "layout"})

_VIEW_PREFIX = "view."


def resolve(
    config: LayoutConfig | None,
    catalog: TopicCatalog,
    enabled: Callable[[str], bool],
    registered: Callable[[str], bool],
) -> LayoutData:
    """The layout (`None`: the default one) with availability, bar targets and topics."""
    if config is None:
        config = default_layout(catalog, enabled)

    def usable(topics: Iterable[str]) -> list[str]:
        return [topic for topic in topics if registered(topic) and enabled(topic)]

    screens = [
        LayoutScreen(
            name=screen.name,
            icon=screen.icon,
            color=screen.color,
            widgets=[_widget(widget, catalog, usable) for widget in screen.widgets],
        )
        for screen in config.screens
    ]
    needed: set[str] = set(usable(FIXED_BAR_TOPICS))
    for screen in screens:
        for widget in screen.widgets:
            if widget.available:
                needed.update(usable(widget.topics))

    bar: list[LayoutBarEntry] = []
    for entry in config.bar:
        kind: BarKind
        if isinstance(entry, BarCounter):
            kind, topic = "counter", f"{_VIEW_PREFIX}{entry.counter}.counter"
            topics: tuple[str, ...] = (topic,)
            bound = _bound_to_source(entry.counter)
        else:
            # `LayoutConfig` accepts only the typed names (`BAR_COUNTERS`) as strings.
            kind, topics = cast(BarKind, entry), BAR_TOPICS[entry]
            topic = topics[0]
            bound = _bound_to(topics)
        on = usable(topics)
        if not on:
            continue
        needed.update(on)
        bar.append(LayoutBarEntry(kind=kind, topic=topic, screen=_first_screen(screens, bound)))

    return LayoutData(
        bar=bar,
        screens=screens,
        macros_screen=_first_screen(screens, lambda widget: widget.type == "macros"),
        topics=sorted(needed - ALWAYS_SUBSCRIBED),
    )


def _widget(
    widget: WidgetConfig,
    catalog: TopicCatalog,
    usable: Callable[[Iterable[str]], list[str]],
) -> LayoutWidget:
    spec = catalog.widgets.get(widget.type)
    topics = [] if spec is None else list(spec.topics(widget.options))
    reason: UnavailableReason | None = None
    if spec is None:
        reason = "unknown_type"
    elif not usable(topics):
        reason = "module_off"
    return LayoutWidget(
        type=widget.type,
        at=widget.at,
        size=widget.size,
        options=dict(widget.options),
        topics=topics,
        available=reason is None,
        reason=reason,
    )


def _bound_to(topics: Iterable[str]) -> Callable[[LayoutWidget], bool]:
    wanted = frozenset(topics)
    return lambda widget: not wanted.isdisjoint(widget.topics)


def _bound_to_source(source: str) -> Callable[[LayoutWidget], bool]:
    """A module's counter shows a screen with a widget of its source topic or of its views."""

    def bound(widget: LayoutWidget) -> bool:
        return any(
            topic == source
            or (
                topic.startswith(_VIEW_PREFIX)
                and topic[len(_VIEW_PREFIX) :].rpartition(".")[0] == source
            )
            for topic in widget.topics
        )

    return bound


def _first_screen(screens: list[LayoutScreen], bound: Callable[[LayoutWidget], bool]) -> int | None:
    return next(
        (
            index
            for index, screen in enumerate(screens)
            if any(widget.available and bound(widget) for widget in screen.widgets)
        ),
        None,
    )
