"""`protocol/widget_sizes.json`: the widget catalog's sizes, read by the display's tests."""

import json
from pathlib import Path

from zerknij.catalog import full_catalog
from zerknij.layout.sizes import widget_sizes, widget_sizes_json

SIZES_FILE = Path(__file__).parents[2] / "protocol" / "widget_sizes.json"

REGENERATE = (
    "uv run python -c 'from zerknij.layout.sizes import widget_sizes_json; "
    'print(widget_sizes_json(), end="")\' > protocol/widget_sizes.json'
)


def test_sizes_cover_every_widget_type_sorted() -> None:
    widgets = full_catalog().widgets
    sizes = widget_sizes()
    assert list(sizes) == sorted(widgets)
    for name, spec in widgets.items():
        assert sizes[name] == {"min": list(spec.min_size), "max": list(spec.max_size)}


def test_known_sizes() -> None:
    sizes = widget_sizes()
    assert sizes["meeting_next"] == {"min": [3, 2], "max": [6, 2]}
    assert sizes["disk"] == {"min": [2, 1], "max": [6, 1]}
    assert sizes["value"] == {"min": [1, 1], "max": [3, 2]}


def test_json_is_sorted_and_parses_back() -> None:
    text = widget_sizes_json()
    assert text.endswith("}\n")
    assert json.loads(text) == widget_sizes()


def test_sizes_file_is_current() -> None:
    assert SIZES_FILE.read_text(encoding="utf-8") == widget_sizes_json(), (
        f"Nieaktualny protocol/widget_sizes.json. Uruchom: {REGENERATE}"
    )
