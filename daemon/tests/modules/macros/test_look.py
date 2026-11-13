"""Macro look contract (icons, colors, favorites): `modules/macros/look.py`, `protocol/macro_icons.json`."""

import json
from pathlib import Path

from zerknij.contracts.browser import TAB_GROUP_COLORS
from zerknij.modules.macros.look import BUILTIN_LOOKS, FAVORITES_MAX, MACRO_COLORS, MACRO_ICONS

ICONS_FILE = Path(__file__).resolve().parents[3] / "protocol" / "macro_icons.json"


def test_icons_are_unique_names() -> None:
    assert len(MACRO_ICONS) == 54
    assert len(set(MACRO_ICONS)) == len(MACRO_ICONS)
    assert MACRO_ICONS[0] == "mail"
    assert MACRO_ICONS[-1] == "memory"


def test_macro_icons_has_memory() -> None:
    """`memory` is the default layout's Komputer tab icon (layouts spec §5)."""
    assert "memory" in MACRO_ICONS
    assert "memory" in json.loads(ICONS_FILE.read_text(encoding="utf-8"))["icons"]


def test_colors_are_tab_group_colors() -> None:
    assert MACRO_COLORS == TAB_GROUP_COLORS


def test_favorites_max() -> None:
    assert FAVORITES_MAX == 3


def test_builtin_looks_use_known_icons_and_colors() -> None:
    assert BUILTIN_LOOKS == {
        "standup": ("record_voice_over", "purple"),
        "branch.open_ticket": ("confirmation_number", "blue"),
        "settings.open": ("settings", "grey"),
    }
    for icon, color in BUILTIN_LOOKS.values():
        assert icon in MACRO_ICONS
        assert color in MACRO_COLORS


def test_macro_icons_file_matches_constants() -> None:
    text = ICONS_FILE.read_text(encoding="utf-8")
    assert json.loads(text) == {"icons": list(MACRO_ICONS), "colors": list(MACRO_COLORS)}
    assert text.endswith("\n")
    assert (
        text
        == json.dumps(
            {"icons": list(MACRO_ICONS), "colors": list(MACRO_COLORS)}, indent=2, ensure_ascii=False
        )
        + "\n"
    )
