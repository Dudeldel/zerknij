"""Widget sizes for the display: `protocol/widget_sizes.json` (type → `min`, `max` in cells).

The display's tests check that every widget type it registers has the catalog's minimum,
so a size raised on one side cannot drift from the other.
"""

import json

from zerknij.catalog import full_catalog


def widget_sizes() -> dict[str, dict[str, list[int]]]:
    """Every widget type of the catalog with its `[columns, rows]` minimum and maximum."""
    widgets = full_catalog().widgets
    return {
        name: {"min": list(widgets[name].min_size), "max": list(widgets[name].max_size)}
        for name in sorted(widgets)
    }


def widget_sizes_json() -> str:
    return json.dumps(widget_sizes(), indent=2, ensure_ascii=False, sort_keys=True) + "\n"
