"""Builds the brand logo font (Simple Icons, CC0) for tools/gen-fonts.sh.

Run from the repo directory (gen-fonts.sh calls it itself):

    uv run --no-project --with fonttools==4.61.1 tools/gen_brand_font.py

Downloads the npm package simple-icons@16.34.0 into assets-src/ (the package does not
go into the repo), converts icons/<slug>.svg into TrueType glyphs and writes
assets-src/ds-brands.ttf and assets-src/ds-brands.codepoints (format like the
Material Symbols .codepoints file: "name hex_code"). Metrics as in Material
Symbols (em 960, height 1056 above and 96 below the baseline), and the logo occupies
the LOGO_BOX square in the middle of the em, so the glyphs look like Material
Symbols icons and work as part of them in ds_icons_24 and ds_icons_32.
"""

from __future__ import annotations

import hashlib
import io
import re
import tarfile
import urllib.request
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.svgLib.path import parse_path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets-src"

PACKAGE_URL = "https://registry.npmjs.org/simple-icons/-/simple-icons-16.34.0.tgz"
PACKAGE_FILE = SRC / "simple-icons-16.34.0.tgz"
PACKAGE_SHA256 = "25887ddf96a084a82f9181dc3a7e99750d6b5ac4339fe9321d0e2bf14669dc65"

# Simple Icons slug and the glyph's code point (private use area B, outside Material Symbols).
BRANDS = {
    "googlemeet": 0x10FF00,
    "messenger": 0x10FF01,
    "whatsapp": 0x10FF02,
    "jira": 0x10FF03,
    "bitbucket": 0x10FF04,
    "claude": 0x10FF05,
    "spotify": 0x10FF06,
    "discord": 0x10FF07,
}

UPM = 960
ASCENT = 1056
DESCENT = -96
# Logo (viewBox 24×24) in a square of side LOGO_BOX, centered in the em.
# Material Symbols draws in a field of 800 units; a full logo looks heavier
# in the same field, so it is slightly smaller.
LOGO_BOX = 760
SVG_SIZE = 24.0

_PATH = re.compile(rb'<path d="([^"]+)"')


def package() -> bytes:
    if not PACKAGE_FILE.exists():
        SRC.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(PACKAGE_URL) as response:
            PACKAGE_FILE.write_bytes(response.read())
    data = PACKAGE_FILE.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != PACKAGE_SHA256:
        raise SystemExit(f"Wrong SHA-256 sum of {PACKAGE_FILE.name}: {digest}")
    return data


def svg_paths(data: bytes) -> dict[str, bytes]:
    paths: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for slug in BRANDS:
            member = tar.extractfile(f"package/icons/{slug}.svg")
            if member is None:
                raise SystemExit(f"icons/{slug}.svg missing from the package")
            svg = member.read()
            if b'viewBox="0 0 24 24"' not in svg:
                raise SystemExit(f"{slug}.svg: viewBox other than 0 0 24 24")
            found = _PATH.findall(svg)
            if len(found) != 1:
                raise SystemExit(f"{slug}.svg: expected one path, found {len(found)}")
            paths[slug] = found[0]
    return paths


def glyph(path: bytes):
    pen = TTGlyphPen(None)
    scale = LOGO_BOX / SVG_SIZE
    margin = (UPM - LOGO_BOX) / 2
    # SVG has the y axis pointing down, the font up; the logo is centered in the em (0..UPM).
    transform = (scale, 0, 0, -scale, margin, UPM - margin)
    parse_path(path.decode("ascii"), TransformPen(Cu2QuPen(pen, 1.0, reverse_direction=True), transform))
    return pen.glyph()


def main() -> None:
    paths = svg_paths(package())
    names = [".notdef", *BRANDS]
    empty = TTGlyphPen(None)
    glyphs = {".notdef": empty.glyph()}
    for slug, path in paths.items():
        glyphs[slug] = glyph(path)

    builder = FontBuilder(UPM, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({code: slug for slug, code in BRANDS.items()})
    builder.setupGlyf(glyphs)
    # Left side bearing equal to the glyph's xMin, otherwise font readers shift the outline.
    metrics = {".notdef": (0, 0)}
    for slug in BRANDS:
        metrics[slug] = (UPM, min(x for x, _ in glyphs[slug].coordinates))
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=ASCENT, descent=DESCENT)
    builder.setupNameTable({"familyName": "Zerknij Brands", "styleName": "Regular"})
    builder.setupOS2(
        sTypoAscender=ASCENT, sTypoDescender=DESCENT, usWinAscent=ASCENT, usWinDescent=-DESCENT
    )
    builder.setupPost()
    builder.save(SRC / "ds-brands.ttf")

    lines = [f"{slug} {code:x}\n" for slug, code in BRANDS.items()]
    (SRC / "ds-brands.codepoints").write_text("".join(lines), encoding="ascii")
    print(f"Done: {SRC / 'ds-brands.ttf'}")


if __name__ == "__main__":
    main()
