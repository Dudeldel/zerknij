"""The layout editor's catalog: the body of `GET /api/v1/settings/layout` (layout editor plan,
"Editor payload").

The panel edits the `layout` key it reads from `/config`; this payload gives it the rest: the
composed default layout, the grid and its limits, every widget type (owner, name key, icon,
sizes, options with their values) and the bar entries. Availability follows `resolve`: a widget
or a bar entry is available when at least one of its topics is registered and not `disabled`.
A widget is available with the first value of each option, and an option's value when the
widget would be with that value and every other option held at its first value; a generic widget
(`list`, `value`, `counter`) whose view no topic offers is not.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast, get_args, get_origin

from zerknij.catalog import TopicCatalog
from zerknij.core.model import Strict
from zerknij.core.modules import Module, WidgetSpec
from zerknij.core.topics import TopicStatus
from zerknij.core.views import ViewShape, view_topic
from zerknij.layout.config import (
    BAR_COUNTERS,
    GRID_COLS,
    GRID_ROWS,
    MAX_BAR,
    MAX_NAME,
    MAX_SCREENS,
    BarCounter,
    layout_to_raw,
)
from zerknij.layout.defaults import BAR_TOPICS, DEFAULT_SCREENS, default_layout

__all__ = [
    "GENERIC_WIDGETS",
    "EditorBarEntry",
    "EditorGrid",
    "EditorLimits",
    "EditorOption",
    "EditorOptionValue",
    "EditorWidget",
    "LayoutEditorPayload",
    "OptionChoices",
    "TypedBarCounter",
    "editor_payload",
    "widget_options",
    "widget_text_key",
]

# The generic widgets, in the editor's order; each one's `topic` option names a view's source.
GENERIC_WIDGETS: tuple[ViewShape, ...] = ("list", "value", "counter")
_TOPIC_OPTION = "topic"
# The typed counters of the top bar (`BAR_COUNTERS`, pinned equal by a test).
TypedBarCounter = Literal["mail", "chats", "messengers", "jira", "bitbucket"]

TopicState = Callable[[str], TopicStatus | None]


class EditorGrid(Strict):
    columns: int
    rows: int


class EditorLimits(Strict):
    screens: int
    bar: int
    name: int


class EditorOptionValue(Strict):
    value: str
    text_key: str | None  # None: a topic name, shown as it is
    available: bool


class EditorOption(Strict):
    name: str
    text_key: str
    values: list[EditorOptionValue]
    default: str | None  # None for `topic`: the user chooses


class EditorWidget(Strict):
    type: str
    module: str | None  # the owning module's id; None for a core widget
    text_key: str
    icon: str
    min: tuple[int, int]
    max: tuple[int, int]
    available: bool
    options: list[EditorOption]


class EditorBarEntry(Strict):
    entry: TypedBarCounter | BarCounter
    text_key: str
    available: bool


class LayoutEditorPayload(Strict):
    default: dict[str, Any]
    grid: EditorGrid
    limits: EditorLimits
    widgets: list[EditorWidget]
    bar: list[EditorBarEntry]


@dataclass(frozen=True)
class OptionChoices:
    """An option of a widget type: its name and its values (None: the generic widget's `topic`,
    whose values are the topics with that view)."""

    name: str
    values: tuple[str, ...] | None


def widget_options(spec: WidgetSpec) -> tuple[OptionChoices, ...]:
    """The options of `spec` the editor lists: a `Literal` of strings gives its values, and the
    `topic` of a generic widget the topics with its view. Any other option is a `ValueError`."""
    if spec.options is None:
        return ()
    found: list[OptionChoices] = []
    for name, field in spec.options.model_fields.items():
        if name == _TOPIC_OPTION and spec.type in GENERIC_WIDGETS:
            found.append(OptionChoices(name, None))
            continue
        values = get_args(field.annotation)
        if (
            get_origin(field.annotation) is Literal
            and values
            and all(isinstance(value, str) for value in values)
        ):
            found.append(OptionChoices(name, values))
            continue
        raise ValueError(f"widget {spec.type!r}: option {name!r} cannot be listed in the editor")
    return tuple(found)


def widget_text_key(spec: WidgetSpec, module: str | None) -> str:
    """The key of the widget type's name: its module's catalog, or the core's."""
    return f"panel.layout.widget.{spec.type}" if module is None else f"{module}.widget.{spec.type}"


def editor_payload(
    catalog: TopicCatalog, modules: Sequence[Module[Any, Any]], topic_state: TopicState
) -> LayoutEditorPayload:
    """The editor's catalog for the running daemon (`topic_state`: a registered topic's status
    in the store, None for a topic that is not registered)."""

    def enabled(topic: str) -> bool:
        status = topic_state(topic)
        return status is not None and status != TopicStatus.DISABLED

    def usable(topics: Iterable[str]) -> bool:
        return any(map(enabled, topics))

    owners = {widget.type: module.id for module in modules for widget in module.widgets}
    sources = _view_sources(catalog, topic_state)
    specs = sorted(enumerate(catalog.widgets.values()), key=lambda item: _order(*item))
    widgets = [_widget(spec, owners.get(spec.type), sources, usable) for _, spec in specs]
    bar = [
        EditorBarEntry(
            entry=cast(TypedBarCounter, kind),
            text_key=f"panel.layout.bar.{kind}",
            available=usable(BAR_TOPICS[kind]),
        )
        for kind in BAR_COUNTERS
    ]
    bar += [
        EditorBarEntry(
            entry=BarCounter(counter=topic),
            text_key="panel.layout.bar.counter",
            available=usable((view_topic(topic, "counter"),)),
        )
        for topic in sources["counter"]
    ]
    return LayoutEditorPayload(
        default=layout_to_raw(default_layout(catalog, enabled)),
        grid=EditorGrid(columns=GRID_COLS, rows=GRID_ROWS),
        limits=EditorLimits(screens=MAX_SCREENS, bar=MAX_BAR, name=MAX_NAME),
        widgets=widgets,
        bar=bar,
    )


_SCREEN_IDS = [screen.id for screen in DEFAULT_SCREENS]


def _order(index: int, spec: WidgetSpec) -> tuple[int, int, int]:
    """By the first default placement (screen, then order), then the widgets without one in
    catalog order, then the generic ones."""
    if spec.type in GENERIC_WIDGETS:
        return (2, GENERIC_WIDGETS.index(spec.type), 0)
    if spec.defaults:
        first = min(
            (
                _SCREEN_IDS.index(p.screen) if p.screen in _SCREEN_IDS else len(_SCREEN_IDS),
                p.order,
            )
            for p in spec.defaults
        )
        return (0, *first)
    return (1, index, 0)


def _view_sources(catalog: TopicCatalog, topic_state: TopicState) -> Mapping[str, list[str]]:
    """Per view shape, the topics with a registered view of that shape, in catalog order."""
    return {
        shape: [
            spec.name
            for spec in catalog.topics.values()
            if shape in spec.views and topic_state(view_topic(spec.name, shape)) is not None
        ]
        for shape in GENERIC_WIDGETS
    }


def _option_default(spec: WidgetSpec, option: OptionChoices) -> str | None:
    """The options model's own default for the field when it is one of the values, else the
    first value; None for a generic widget's `topic` (the user chooses)."""
    if option.values is None:
        return None
    assert spec.options is not None  # an option comes from the options model
    field = spec.options.model_fields[option.name]
    if not field.is_required() and field.default in option.values:
        return cast(str, field.default)
    return option.values[0]


def _widget(
    spec: WidgetSpec,
    module: str | None,
    sources: Mapping[str, list[str]],
    usable: Callable[[Iterable[str]], bool],
) -> EditorWidget:
    choices = [
        (option, sources[spec.type] if option.values is None else list(option.values))
        for option in widget_options(spec)
    ]
    first = {option.name: values[0] if values else None for option, values in choices}

    def available(options: Mapping[str, str | None]) -> bool:
        return None not in options.values() and usable(spec.topics(options))

    options = [
        EditorOption(
            name=option.name,
            text_key=f"panel.layout.option.{option.name}",
            values=[
                EditorOptionValue(
                    value=value,
                    text_key=None if option.values is None else f"panel.layout.value.{value}",
                    available=available({**first, option.name: value}),
                )
                for value in values
            ],
            default=_option_default(spec, option),
        )
        for option, values in choices
    ]
    return EditorWidget(
        type=spec.type,
        module=module,
        text_key=widget_text_key(spec, module),
        icon=spec.icon,
        min=spec.min_size,
        max=spec.max_size,
        available=available(first),
        options=options,
    )
