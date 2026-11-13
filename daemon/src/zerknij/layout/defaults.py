"""The default layout (spec §5): today's screens composed from the enabled topics.

Which widgets go on a default screen, and in which order, comes from the catalog's
`DefaultPlacement`s; this file holds the screens (id, name, icon, color) and their full
arrangements. A screen with every default widget present uses its full arrangement; otherwise
the present widgets, in order, follow a template by their count, with a size above the
widget's maximum clamped (anchored top-left). A template whose slot is smaller than a widget's
minimum gives way to the next larger one (its extra slots stay empty); when even the 4-slot
template does not fit, the widgets keep their full-arrangement places. A screen with no
widgets is dropped.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from zerknij.catalog import TopicCatalog
from zerknij.layout.config import BarCounter, LayoutConfig, ScreenConfig, WidgetConfig

__all__ = ["BAR_TOPICS", "DEFAULT_SCREENS", "TEMPLATES", "DefaultScreen", "default_layout"]

Cell = tuple[int, int]
# A widget's place on the grid: (at, size), both (column, row).
Place = tuple[Cell, Cell]


@dataclass(frozen=True)
class DefaultScreen:
    id: str  # as in `DefaultPlacement.screen`
    name: str
    icon: str
    color: str
    arrangement: tuple[Place, ...]  # by `DefaultPlacement.order`


DEFAULT_SCREENS: tuple[DefaultScreen, ...] = (
    DefaultScreen(
        "start",
        "Start",
        "schedule",
        "orange",
        (((0, 0), (3, 2)), ((0, 2), (3, 2)), ((3, 0), (3, 2)), ((3, 2), (3, 2))),
    ),
    DefaultScreen(
        "comm",
        "Komunikacja",
        "forum",
        "green",
        (((0, 0), (3, 2)), ((3, 0), (3, 2)), ((0, 2), (3, 2)), ((3, 2), (3, 2))),
    ),
    DefaultScreen(
        "work",
        "Praca",
        "confirmation_number",
        "blue",
        (((0, 0), (2, 4)), ((2, 0), (2, 4)), ((4, 0), (2, 4))),
    ),
    DefaultScreen(
        "agents",
        "Agenci",
        "smart_toy",
        "orange",
        (((0, 0), (3, 2)), ((3, 0), (3, 2)), ((0, 2), (3, 2)), ((3, 2), (3, 2))),
    ),
    DefaultScreen(
        "system",
        "Komputer",
        "memory",
        "blue",
        (
            ((0, 0), (2, 2)),
            ((2, 0), (2, 2)),
            ((0, 2), (2, 2)),
            ((2, 2), (2, 2)),
            ((4, 0), (2, 1)),
            ((4, 1), (2, 3)),
        ),
    ),
    DefaultScreen("music", "Muzyka", "music_note", "green", (((0, 0), (6, 3)), ((0, 3), (6, 1)))),
    DefaultScreen("macros", "Makra", "bolt", "pink", (((0, 0), (6, 4)),)),
)

# Places of a screen's remaining widgets by their count, in the screen's order.
TEMPLATES: Mapping[int, tuple[Place, ...]] = {
    1: (((0, 0), (6, 4)),),
    2: (((0, 0), (3, 4)), ((3, 0), (3, 4))),
    3: (((0, 0), (2, 4)), ((2, 0), (2, 4)), ((4, 0), (2, 4))),
    4: (((0, 0), (3, 2)), ((3, 0), (3, 2)), ((0, 2), (3, 2)), ((3, 2), (3, 2))),
}

# The topics of each typed bar counter, in the order of the default bar.
BAR_TOPICS: Mapping[str, tuple[str, ...]] = {
    "mail": ("mail",),
    "chats": ("chat", "discord"),
    "messengers": ("messengers",),
    "jira": ("jira",),
    "bitbucket": ("bitbucket",),
}


@dataclass(frozen=True)
class _Instance:
    type: str
    order: int
    options: dict[str, Any]
    min_size: Cell
    max_size: Cell


def default_layout(catalog: TopicCatalog, enabled: Callable[[str], bool]) -> LayoutConfig:
    """The layout used while the config has none, from the topics `enabled` says are on.

    Built without validation (`model_construct`) for two reasons: the Komputer tab's icon
    `memory` joins the icon vocabulary only with the protocol contract (until then
    `LayoutConfig` would reject it), and a default with nothing enabled has `screens == []`,
    which `LayoutConfig` rejects too. The result is the daemon's own, not user input.
    """
    instances: dict[str, list[_Instance]] = {screen.id: [] for screen in DEFAULT_SCREENS}
    for spec in catalog.widgets.values():
        for placement in spec.defaults:
            options = dict(placement.options)
            if placement.screen in instances and any(map(enabled, spec.topics(options))):
                instances[placement.screen].append(
                    _Instance(spec.type, placement.order, options, spec.min_size, spec.max_size)
                )
    screens = [
        _screen(default, sorted(instances[default.id], key=lambda item: item.order))
        for default in DEFAULT_SCREENS
        if instances[default.id]
    ]
    bar: list[str | BarCounter] = [
        kind for kind, topics in BAR_TOPICS.items() if any(map(enabled, topics))
    ]
    return LayoutConfig.model_construct(bar=bar, screens=screens)


def _screen(default: DefaultScreen, present: list[_Instance]) -> ScreenConfig:
    places = _places(default, present)
    widgets = [
        WidgetConfig.model_construct(
            type=item.type,
            at=at,
            size=(min(size[0], item.max_size[0]), min(size[1], item.max_size[1])),
            options=item.options,
        )
        for item, (at, size) in zip(present, places, strict=True)
    ]
    return ScreenConfig.model_construct(
        name=default.name, icon=default.icon, color=default.color, widgets=widgets
    )


def _places(default: DefaultScreen, present: list[_Instance]) -> tuple[Place, ...]:
    """The places of the present widgets: the full arrangement, the smallest template whose
    slots fit every widget's minimum, or else their places in the full arrangement."""
    if [item.order for item in present] == list(range(len(default.arrangement))):
        return default.arrangement
    for count in range(len(present), max(TEMPLATES) + 1):
        slots = TEMPLATES[count][: len(present)]
        if all(
            item.min_size[0] <= size[0] and item.min_size[1] <= size[1]
            for item, (_, size) in zip(present, slots, strict=True)
        ):
            return slots
    return tuple(default.arrangement[item.order] for item in present)
