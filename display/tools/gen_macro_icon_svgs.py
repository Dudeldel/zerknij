"""Generates the settings panel's macro icons as SVG files from the display's icon font.

Run from the repo directory:

    uv run --no-project --with fonttools==4.61.1 tools/gen_macro_icon_svgs.py

Reads the icon names from ../daemon/protocol/macro_icons.json (`icons`) and draws each glyph
of Material Symbols Rounded, the font tools/gen-fonts.sh converts for the display, with the
variable font at the default of every axis (the instance lv_font_conv draws). The font and its
.codepoints file are downloaded into assets-src/ from the same commit as in gen-fonts.sh
(MS_COMMIT) when missing, and checked against a pinned SHA-256.

Writes ../daemon/src/zerknij/settings_ui/icons/<name>.svg, one path per file, in the em box of
the glyph (x from 0 to the advance, one em above the baseline, y negated, so the viewBox is
"0 -<em> <advance> <em>"). Coordinates are rounded to two decimals. Files of icons no longer
in macro_icons.json are removed. The output is deterministic.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path
from urllib.parse import quote

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets-src"
ICONS_JSON = ROOT.parent / "daemon" / "protocol" / "macro_icons.json"
OUT = ROOT.parent / "daemon" / "src" / "zerknij" / "settings_ui" / "icons"

# The same commit and file name as MS_COMMIT, MS_BASE and MS_NAME in tools/gen-fonts.sh.
MS_COMMIT = "737e3324305806514d7909874fa1818ae1808232"
MS_BASE = f"https://raw.githubusercontent.com/google/material-design-icons/{MS_COMMIT}/variablefont"
MS_NAME = "MaterialSymbolsRounded[FILL,GRAD,opsz,wght]"
FONT_FILE = SRC / f"{MS_NAME}.ttf"
CODEPOINTS_FILE = SRC / f"{MS_NAME}.codepoints"
FONT_SHA256 = "95b24392bb49efd1bc3e92cff4e2452ad094461bab7c97e7d8723fab97e330ca"
CODEPOINTS_SHA256 = "225bd09137103cb7746bc93dc08d08764c9f0c3bd04f4b958d4a3c3c19432dd6"


def fetch(path: Path, sha256: str) -> bytes:
    """The bytes of a pinned source file, downloaded into assets-src/ when missing."""
    if not path.exists():
        SRC.mkdir(parents=True, exist_ok=True)
        url = f"{MS_BASE}/{quote(path.name, safe=',')}"
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != sha256:
            raise SystemExit(f"Wrong SHA-256 sum of {url}: {digest}")
        path.write_bytes(data)
        return data
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise SystemExit(f"Wrong SHA-256 sum of {path.name}: {digest}")
    return data


def codepoints(text: str) -> dict[str, int]:
    table: dict[str, int] = {}
    for line in text.splitlines():
        name, _, code = line.partition(" ")
        if name and code:
            table[name] = int(code, 16)
    return table


def number(value: float) -> str:
    """A coordinate with at most two decimals and no trailing zeros."""
    text = f"{round(value, 2):.2f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def icon_svg(font: TTFont, name: str, code: int, location: dict[str, float]) -> str:
    glyph_name = font.getBestCmap().get(code)
    if glyph_name is None:
        raise SystemExit(f"{name}: U+{code:04X} is not in the font")
    glyphs = font.getGlyphSet(location=location)
    glyph = glyphs[glyph_name]
    em = int(font["head"].unitsPerEm)
    advance = int(glyph.width)

    bounds = BoundsPen(glyphs)
    glyph.draw(bounds)
    if bounds.bounds is None:
        raise SystemExit(f"{name}: the glyph is empty")
    x_min, y_min, x_max, y_max = bounds.bounds
    if x_min < 0 or x_max > advance or y_min < 0 or y_max > em:
        raise SystemExit(
            f"{name}: the outline {bounds.bounds} is outside the em box (0, 0, {advance}, {em})"
        )

    pen = SVGPathPen(glyphs, ntos=number)
    # The font's y axis points up, the SVG's down: the baseline stays at y = 0.
    glyph.draw(TransformPen(pen, (1, 0, 0, -1, 0, 0)))
    path = pen.getCommands()
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 {-em} {advance} {em}" '
        f'fill="currentColor"><path d="{path}"/></svg>\n'
    )


def main() -> None:
    names: list[str] = json.loads(ICONS_JSON.read_text(encoding="utf-8"))["icons"]
    fetch(FONT_FILE, FONT_SHA256)
    table = codepoints(fetch(CODEPOINTS_FILE, CODEPOINTS_SHA256).decode("utf-8"))
    missing = [name for name in names if name not in table]
    if missing:
        raise SystemExit(f"Missing from the .codepoints file: {', '.join(missing)}")

    font = TTFont(FONT_FILE)
    location = {axis.axisTag: axis.defaultValue for axis in font["fvar"].axes}
    OUT.mkdir(parents=True, exist_ok=True)
    for stale in OUT.glob("*.svg"):
        if stale.stem not in names:
            stale.unlink()
    for name in names:
        (OUT / f"{name}.svg").write_text(
            icon_svg(font, name, table[name], location), encoding="utf-8", newline="\n"
        )
    print(f"Done: {len(names)} icons in {OUT}")


if __name__ == "__main__":
    main()
