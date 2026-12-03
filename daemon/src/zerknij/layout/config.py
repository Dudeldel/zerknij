"""The `layout` key of `config.yaml`: a bar of counters and screens of widgets on a 6x4 grid.

Besides the structure and the grid geometry, the size and the options of a widget of a known
type are checked against the widget catalog; an unknown `type` string passes (whether a widget
can be shown is the display's availability, not a config error).
"""

from typing import Any

from pydantic import (
    Field,
    NonNegativeInt,
    PositiveInt,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from zerknij.catalog import full_catalog
from zerknij.core.model import Joined, Strict, custom_error, located_error
from zerknij.layout.grid import GRID_COLS, GRID_ROWS
from zerknij.modules.macros import MACRO_LOOK

__all__ = [
    "BAR_COUNTERS",
    "GRID_COLS",
    "GRID_ROWS",
    "MAX_BAR",
    "MAX_NAME",
    "MAX_SCREENS",
    "BarCounter",
    "CarouselConfig",
    "LayoutConfig",
    "ScreenConfig",
    "WidgetConfig",
    "layout_to_raw",
]

MAX_SCREENS = 8  # the bottom bar holds eight tabs
MAX_BAR = 6
MAX_NAME = 24
# The typed counters of the top bar (a module's own counter is `BarCounter`).
BAR_COUNTERS = ("mail", "chats", "messengers", "jira", "bitbucket")


class _NoOptions(Strict):
    """Options of a widget type that takes none."""


def _size_text(size: tuple[int, int]) -> str:
    return f"{size[0]}×{size[1]}"


class WidgetConfig(Strict):
    """A widget: its type, the top-left cell `at` (column, row) and its `size` in cells."""

    type: str
    at: tuple[NonNegativeInt, NonNegativeInt]
    size: tuple[PositiveInt, PositiveInt]
    options: dict[str, Any] = Field(default_factory=dict, validate_default=True)

    @field_validator("size")
    @classmethod
    def _check_size(cls, value: tuple[int, int], info: ValidationInfo) -> tuple[int, int]:
        spec = full_catalog().widgets.get(info.data.get("type", ""))
        if spec is not None and not (
            spec.min_size[0] <= value[0] <= spec.max_size[0]
            and spec.min_size[1] <= value[1] <= spec.max_size[1]
        ):
            raise custom_error(
                "core.error.layout_size",
                "rozmiar {size} poza zakresem {min}–{max} dla widgetu {type}",
                size=_size_text(value),
                min=_size_text(spec.min_size),
                max=_size_text(spec.max_size),
                type=spec.type,
            )
        return value

    @field_validator("options")
    @classmethod
    def _check_options(cls, value: dict[str, Any], info: ValidationInfo) -> dict[str, Any]:
        spec = full_catalog().widgets.get(info.data.get("type", ""))
        if spec is not None:
            # A type without options gets a model with no fields: any key is "unknown".
            (spec.options or _NoOptions).model_validate(value)
        return value

    @model_validator(mode="after")
    def _check_inside_grid(self) -> "WidgetConfig":
        if self.at[0] + self.size[0] > GRID_COLS or self.at[1] + self.size[1] > GRID_ROWS:
            raise custom_error(
                "core.error.layout_outside",
                "widżet wychodzi poza siatkę {cols}×{rows}",
                cols=GRID_COLS,
                rows=GRID_ROWS,
            )
        return self


class ScreenConfig(Strict):
    """One screen: a tab with a name, an icon and a color, and its widgets."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    icon: str
    color: str | None = None
    widgets: list[WidgetConfig]

    @field_validator("icon")
    @classmethod
    def _check_icon(cls, value: str) -> str:
        if value not in MACRO_LOOK.icons:
            raise custom_error(
                "core.error.layout_icon",
                "nieznana ikona {value}; dozwolone: {allowed}",
                allowed=", ".join(MACRO_LOOK.icons),
                value=value,
            )
        return value

    @field_validator("color")
    @classmethod
    def _check_color(cls, value: str | None) -> str | None:
        if value is not None and value not in MACRO_LOOK.colors:
            raise custom_error(
                "core.error.layout_color",
                "nieznany kolor {value}; dozwolone: {allowed}",
                allowed=", ".join(MACRO_LOOK.colors),
                value=value,
            )
        return value

    @model_validator(mode="after")
    def _check_no_overlap(self) -> "ScreenConfig":
        taken: set[tuple[int, int]] = set()
        for index, widget in enumerate(self.widgets):
            cells = {
                (widget.at[0] + dx, widget.at[1] + dy)
                for dx in range(widget.size[0])
                for dy in range(widget.size[1])
            }
            if cells & taken:
                error = custom_error(
                    "core.error.layout_overlap", "widżet zachodzi na wcześniejszy widżet"
                )
                raise located_error(type(self).__name__, (("widgets", index), error))
            taken |= cells
        return self


class BarCounter(Strict):
    """A bar entry for a module's counter view: `{counter: <topic>}`."""

    counter: str


class LayoutConfig(Strict):
    """The top bar's counters and the screens, in order."""

    bar: list[str | BarCounter]
    screens: list[ScreenConfig]

    @model_validator(mode="after")
    def _check_counts_and_bar(self) -> "LayoutConfig":
        errors: list[tuple[tuple[str | int, ...], PydanticCustomError]] = []
        if not 1 <= len(self.screens) <= MAX_SCREENS:
            error = custom_error(
                "core.error.layout_screens", "ekranów musi być od 1 do {max}", max=MAX_SCREENS
            )
            errors.append((("screens",), error))
        bad_bar: list[tuple[str | int, ...]] = [("bar",)] if len(self.bar) > MAX_BAR else []
        bad_bar += [
            ("bar", index)
            for index, entry in enumerate(self.bar)
            if isinstance(entry, str) and entry not in BAR_COUNTERS
        ]
        for loc in bad_bar:
            error = custom_error(
                "core.error.layout_bar",
                "pasek: najwyżej {max} pozycji, każda to {names} albo licznik modułu",
                max=MAX_BAR,
                names=Joined(BAR_COUNTERS, ", "),
            )
            errors.append((loc, error))
        if errors:
            raise located_error(type(self).__name__, *errors)
        return self


class CarouselConfig(Strict):
    """The core key `carousel`: whether the display advances to the next screen by itself, and
    every `interval` seconds (a touch pauses it for a minute). Sent in the `layout` topic."""

    auto_advance: bool = True
    interval: int = Field(default=15, ge=5, le=600)


def layout_to_raw(config: LayoutConfig) -> dict[str, Any]:
    """The key's YAML shape of `config`: `color` only when set, `options` only when non-empty,
    `at` and `size` as two-element lists, a module counter as `{counter: <topic>}`.

    `LayoutConfig.model_validate(layout_to_raw(config)) == config` for a valid config.
    """
    return {
        "bar": [
            {"counter": entry.counter} if isinstance(entry, BarCounter) else entry
            for entry in config.bar
        ],
        "screens": [_screen_to_raw(screen) for screen in config.screens],
    }


def _screen_to_raw(screen: ScreenConfig) -> dict[str, Any]:
    raw: dict[str, Any] = {"name": screen.name, "icon": screen.icon}
    if screen.color is not None:
        raw["color"] = screen.color
    raw["widgets"] = [_widget_to_raw(widget) for widget in screen.widgets]
    return raw


def _widget_to_raw(widget: WidgetConfig) -> dict[str, Any]:
    raw: dict[str, Any] = {"type": widget.type, "at": list(widget.at), "size": list(widget.size)}
    if widget.options:
        raw["options"] = dict(widget.options)
    return raw
