"""The macro editor's look (`settings_ui/lib/macro_look.js`) against the macros module, the
protocol file `macro_icons.json` and the display's colours (`ds_macro_look.c`, `ds_theme.h`).
"""

import json
import re
from pathlib import Path

from zerknij.modules.macros import MACRO_LOOK
from zerknij.modules.macros.config import MACRO_ID_MAX
from zerknij.settings.static import settings_ui_dir

UI_DIR = Path(str(settings_ui_dir()))
LOOK_JS = UI_DIR / "lib" / "macro_look.js"
DAEMON_DIR = Path(__file__).resolve().parents[2]
ICONS_FILE = DAEMON_DIR / "protocol" / "macro_icons.json"
DISPLAY_UI = DAEMON_DIR.parent / "display" / "src" / "ui"


def _js_object(name: str) -> dict[str, str]:
    """The string entries of `export const <name> = Object.freeze({...})` in macro_look.js."""
    text = LOOK_JS.read_text(encoding="utf-8")
    match = re.search(rf"export const {name} = Object\.freeze\(\{{(.*?)\}}\);", text, re.S)
    assert match is not None, name
    return dict(re.findall(r'(\w+): "([^"]*)"', match.group(1)))


def _js_constant(name: str) -> str:
    text = LOOK_JS.read_text(encoding="utf-8")
    match = re.search(rf'export const {name} = "?([^";]*)"?;', text)
    assert match is not None, name
    return match.group(1)


def _display_colors() -> dict[str, str]:
    """Colour name -> `#rrggbb` as the display draws it: `COLORS` in ds_macro_look.c through the
    defines in ds_theme.h."""
    theme = (DISPLAY_UI / "ds_theme.h").read_text(encoding="utf-8")
    defines = dict(re.findall(r"#define (DS_C_\w+)\s+0x([0-9a-fA-F]{6})", theme))
    look = (DISPLAY_UI / "ds_macro_look.c").read_text(encoding="utf-8")
    table = re.search(r"\} COLORS\[\] = \{(.*?)\};", look, re.S)
    assert table is not None
    entries = re.findall(r'\{"(\w+)", (DS_C_\w+)\}', table.group(1))
    return {name: f"#{defines[macro].lower()}" for name, macro in entries}


def test_colors_match_the_macros_module_and_the_display() -> None:
    hexes = _js_object("MACRO_COLOR_HEX")
    protocol = json.loads(ICONS_FILE.read_text(encoding="utf-8"))["colors"]
    assert list(hexes) == list(MACRO_LOOK.colors) == protocol
    assert hexes == _display_colors()
    # A macro without a colour: the display's `DS_C_MACROS`, the colour named here.
    theme = (DISPLAY_UI / "ds_theme.h").read_text(encoding="utf-8")
    default = re.search(r"#define DS_C_MACROS\s+0x([0-9a-fA-F]{6})", theme)
    assert default is not None
    assert hexes[_js_constant("DEFAULT_COLOR")] == f"#{default.group(1).lower()}"


def test_icons_match_macro_icons_json() -> None:
    protocol = json.loads(ICONS_FILE.read_text(encoding="utf-8"))["icons"]
    assert list(MACRO_LOOK.icons) == protocol
    served = sorted(path.stem for path in (UI_DIR / "icons").glob("*.svg"))
    assert served == sorted(protocol)
    # A macro without an icon: the display's bolt (`ds_macro_look`).
    assert _js_constant("DEFAULT_ICON") == "bolt"
    assert "DS_ICON_BOLT" in (DISPLAY_UI / "ds_macro_look.c").read_text(encoding="utf-8")


def test_id_max_matches_the_config() -> None:
    assert int(_js_constant("MACRO_ID_MAX")) == MACRO_ID_MAX
