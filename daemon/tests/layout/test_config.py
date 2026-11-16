"""The `layout` config key: structure and grid geometry (the widget catalog's checks come later)."""

from typing import Any

import pytest

from zerknij.catalog import full_catalog
from zerknij.config import validate_config_raw
from zerknij.core.model import FieldError
from zerknij.i18n import load_texts
from zerknij.layout.config import (
    GRID_COLS,
    GRID_ROWS,
    MAX_BAR,
    MAX_NAME,
    MAX_SCREENS,
    LayoutConfig,
    layout_to_raw,
)
from zerknij.layout.defaults import default_layout
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.macros import MACRO_LOOK

ICON = MACRO_LOOK.icons[0]
COLOR = MACRO_LOOK.colors[0]


def widget(
    type_: str = "clock",
    at: tuple[int, int] = (0, 0),
    size: tuple[int, int] = (1, 1),
    **options: Any,
) -> dict[str, Any]:
    entry: dict[str, Any] = {"type": type_, "at": list(at), "size": list(size)}
    if options:
        entry["options"] = options
    return entry


def screen(*widgets: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {"name": "Main", "icon": ICON, "widgets": list(widgets), **fields}


def check(layout: dict[str, Any]) -> tuple[Any, list[FieldError]]:
    config, errors = validate_config_raw({"version": 2, "layout": layout})
    assert (config is None) == bool(errors)
    return config, errors


def codes(layout: dict[str, Any]) -> list[tuple[tuple[str | int, ...], str]]:
    _, errors = check(layout)
    return [(error.path, error.code) for error in errors]


def test_valid_layout_loads() -> None:
    raw = {
        "bar": ["mail", {"counter": "tasks"}],
        "screens": [
            screen(
                widget("mail", (0, 0), (3, 2)),
                widget("list", (3, 0), (3, 4), topic="tasks"),
                color=COLOR,
            ),
            screen(),
        ],
    }
    config, errors = check(raw)
    assert errors == []
    layout = config.layout
    assert isinstance(layout, LayoutConfig)
    assert layout.bar[0] == "mail"
    assert layout.bar[1].counter == "tasks"  # type: ignore[union-attr]
    first = layout.screens[0]
    assert (first.name, first.icon, first.color) == ("Main", ICON, COLOR)
    assert first.widgets[1].at == (3, 0)
    assert first.widgets[1].size == (3, 4)
    assert first.widgets[1].options == {"topic": "tasks"}
    assert layout.screens[1].color is None
    assert layout.screens[1].widgets == []
    assert first.widgets[0].options == {}


def test_no_layout_is_none() -> None:
    config, errors = validate_config_raw({"version": 2})
    assert errors == []
    assert config is not None
    assert config.layout is None


@pytest.mark.parametrize(
    ("at", "size"),
    [
        ((GRID_COLS, 0), (1, 1)),  # starts right of the grid
        ((0, GRID_ROWS), (1, 1)),  # starts under the grid
        ((GRID_COLS - 1, 0), (2, 1)),  # sticks out on the right
        ((0, GRID_ROWS - 1), (1, 2)),  # sticks out at the bottom
        ((0, 0), (GRID_COLS + 1, 1)),
        ((0, 0), (1, GRID_ROWS + 1)),
    ],
)
def test_widget_outside_grid(at: tuple[int, int], size: tuple[int, int]) -> None:
    layout = {"screens": [screen(), screen(widget(), widget(at=at, size=size))], "bar": []}
    assert codes(layout) == [(("layout", "screens", 1, "widgets", 1), "core.error.layout_outside")]


def test_widgets_on_the_grid_edge_fit() -> None:
    last = widget(at=(GRID_COLS - 1, GRID_ROWS - 1))
    assert check({"bar": [], "screens": [screen(last, widget(size=(GRID_COLS, 1)))]})[1] == []


def test_widgets_overlap_reported_at_later_widget() -> None:
    layout = {
        "bar": [],
        "screens": [
            screen(
                widget(at=(0, 0), size=(2, 2)),
                widget(at=(4, 0)),
                widget(at=(1, 1), size=(2, 2)),
            ),
            # The same cells on another screen are not an overlap.
            screen(widget(at=(0, 0), size=(2, 2))),
        ],
    }
    assert codes(layout) == [(("layout", "screens", 0, "widgets", 2), "core.error.layout_overlap")]


def test_touching_widgets_do_not_overlap() -> None:
    layout = {"bar": [], "screens": [screen(widget(size=(2, 2)), widget(at=(2, 0), size=(2, 2)))]}
    assert check(layout)[1] == []


def test_too_many_screens() -> None:
    assert check({"bar": [], "screens": [screen()] * MAX_SCREENS})[1] == []
    assert codes({"bar": [], "screens": [screen()] * (MAX_SCREENS + 1)}) == [
        (("layout", "screens"), "core.error.layout_screens")
    ]
    assert codes({"bar": [], "screens": []}) == [
        (("layout", "screens"), "core.error.layout_screens")
    ]


def test_too_many_bar_entries() -> None:
    assert check({"bar": ["mail"] * MAX_BAR, "screens": [screen()]})[1] == []
    assert codes({"bar": ["mail"] * (MAX_BAR + 1), "screens": [screen()]}) == [
        (("layout", "bar"), "core.error.layout_bar")
    ]


def test_unknown_bar_counter() -> None:
    layout = {"bar": ["mail", "mails", {"counter": "tasks"}], "screens": [screen()]}
    assert codes(layout) == [(("layout", "bar", 1), "core.error.layout_bar")]


def test_bad_icon_and_color() -> None:
    layout = {"bar": [], "screens": [screen(), screen(icon="nope", color="nope")]}
    assert codes(layout) == [
        (("layout", "screens", 1, "icon"), "core.error.layout_icon"),
        (("layout", "screens", 1, "color"), "core.error.layout_color"),
    ]


def test_name_length() -> None:
    assert check({"bar": [], "screens": [screen(name="a" * MAX_NAME)]})[1] == []
    for name in ("", "a" * (MAX_NAME + 1)):
        _, errors = check({"bar": [], "screens": [screen(name=name)]})
        assert [e.path for e in errors] == [("layout", "screens", 0, "name")]


def test_unknown_widget_type_passes() -> None:
    layout = {"bar": [], "screens": [screen(widget("no_such_widget", flag=True))]}
    config, errors = check(layout)
    assert errors == []
    assert config.layout.screens[0].widgets[0].type == "no_such_widget"


@pytest.mark.parametrize(
    "bad",
    [
        {"at": [-1, 0]},
        {"at": [0]},
        {"at": [0, 0, 0]},
        {"size": [0, 1]},
        {"size": [1, 0]},
        {"at": "0,0"},
        {"extra": 1},
    ],
)
def test_widget_structure(bad: dict[str, Any]) -> None:
    _, errors = check({"bar": [], "screens": [screen({**widget(), **bad})]})
    assert errors
    assert all(e.path[:4] == ("layout", "screens", 0, "widgets") for e in errors)


def test_layout_error_codes_have_texts() -> None:
    used = {
        "core.error.layout_outside",
        "core.error.layout_overlap",
        "core.error.layout_screens",
        "core.error.layout_bar",
        "core.error.layout_icon",
        "core.error.layout_color",
    }
    for language in ("pl", "en"):
        texts = load_texts(language, BUILTIN_MODULES)  # type: ignore[arg-type]
        assert all(texts.has(code) for code in used), language


def test_layout_to_raw_round_trip() -> None:
    raw = {
        "bar": ["mail", {"counter": "tasks"}],
        "screens": [
            screen(
                widget("mail", (0, 0), (3, 2)),
                widget("list", (3, 0), (3, 4), topic="tasks"),
                color=COLOR,
            ),
            screen(widget("cpu", (0, 0), (2, 2)), name="Second"),
        ],
    }
    config = LayoutConfig.model_validate(raw)
    # The key's YAML shape: `color` only when set, `options` only when non-empty.
    assert layout_to_raw(config) == raw
    assert LayoutConfig.model_validate(layout_to_raw(config)) == config
    default = default_layout(full_catalog(), lambda topic: True)
    assert LayoutConfig.model_validate(layout_to_raw(default)) == default
