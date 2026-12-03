"""Data of the `layout` topic: the resolved layout the display draws (spec §7)."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from zerknij.layout.grid import GRID_COLS, GRID_ROWS

__all__ = [
    "BarKind",
    "GridSize",
    "LayoutBarEntry",
    "LayoutCarousel",
    "LayoutData",
    "LayoutScreen",
    "LayoutWidget",
    "UnavailableReason",
]

# Why a widget is not available (`LayoutWidget.reason`).
UnavailableReason = Literal["unknown_type", "module_off"]
# The kinds of a top bar entry: a typed counter or `counter` (a module's counter view).
BarKind = Literal["mail", "chats", "messengers", "jira", "bitbucket", "counter"]


class GridSize(BaseModel):
    cols: int = GRID_COLS
    rows: int = GRID_ROWS


class LayoutWidget(BaseModel):
    """A widget of a screen with the topics it reads and whether the display can show it.

    `reason` says why it cannot: `unknown_type` (no such widget type; `topics` is empty) or
    `module_off` (none of its topics is registered and enabled).
    """

    type: str
    at: tuple[int, int]
    size: tuple[int, int]
    options: dict[str, Any] = Field(default_factory=dict)
    topics: list[str]
    available: bool
    reason: UnavailableReason | None = None


class LayoutScreen(BaseModel):
    name: str
    icon: str
    color: str | None = None
    widgets: list[LayoutWidget]


class LayoutBarEntry(BaseModel):
    """A counter of the top bar: a typed counter name or `counter` (a module's counter view).

    `topic` is the topic the counter reads; `screen` the index of the first screen with an
    available widget bound to it (what a tap shows), or None. A `chats` entry counts chat and
    discord together (its `topic` is always `chat`).
    """

    kind: BarKind
    topic: str
    screen: int | None


class LayoutCarousel(BaseModel):
    """The core key `carousel`: whether the display advances to the next screen by itself, and
    every `interval_s` seconds."""

    auto_advance: bool = True
    interval_s: int = 15


class LayoutData(BaseModel):
    version: Literal[1] = 1
    grid: GridSize = Field(default_factory=GridSize)
    bar: list[LayoutBarEntry]
    screens: list[LayoutScreen]
    # The first screen with an available `macros` widget (the macros button), or None.
    macros_screen: int | None
    # Every topic the layout and the fixed bar need, besides the four the display always has.
    topics: list[str]
    carousel: LayoutCarousel = Field(default_factory=LayoutCarousel)
