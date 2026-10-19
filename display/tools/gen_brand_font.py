"""Builds the brand logo font for tools/gen-fonts.sh.

Run from the repo directory (gen-fonts.sh calls it itself):

    uv run --no-project --with fonttools==4.61.1 tools/gen_brand_font.py

Two kinds of sources, both outside the repo (assets-src/LICENSES.md records them):

- Simple Icons (CC0): downloads the npm package simple-icons@16.34.0 into assets-src/
  and takes icons/<slug>.svg (viewBox 0 0 24 24, one path) for every slug in BRANDS;
- local SVG files in assets-src/ (LOCAL_SVGS), put there by hand, each with a pinned
  SHA-256: any viewBox, every <path d> goes into the one glyph; a transform, a <g>
  with attributes, a <path> with attributes other than d or a shape other than
  <path> is an error (pick another file).

Converts them into TrueType glyphs and writes assets-src/ds-brands.ttf and
assets-src/ds-brands.codepoints (format like the Material Symbols .codepoints file:
"name hex_code"). Metrics as in Material Symbols (em 960, height 1056 above and 96
below the baseline), and the logo is scaled to fit the LOGO_BOX square in the middle
of the em (aspect ratio kept, centred), so the glyphs look like Material Symbols icons
and work as part of them in ds_icons_24 and ds_icons_32.
"""

from __future__ import annotations

import hashlib
import io
import re
import tarfile
import urllib.request
import xml.etree.ElementTree as ET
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

# Local SVG files: glyph name -> (file in assets-src/, SHA-256, code point).
LOCAL_SVGS = {
    "openai": (
        "openai-logomark.svg",
        "ca35a5723163b6a766b8b37de9bedd24c2b3ae81d3caa4b9429ccb91ef873cc7",
        0x10FF08,
    ),
}

UPM = 960
ASCENT = 1056
DESCENT = -96
# Logo scaled to fit a square of side LOGO_BOX, centered in the em.
# Material Symbols draws in a field of 800 units; a full logo looks heavier
# in the same field, so it is slightly smaller.
LOGO_BOX = 760
SIMPLE_ICONS_VIEWBOX = (0.0, 0.0, 24.0, 24.0)

_PATH = re.compile(rb'<path d="([^"]+)"')
_SVG_NS = "{http://www.w3.org/2000/svg}"
# Elements without geometry that may appear in a local SVG.
_IGNORED = {"title", "desc", "metadata"}

ViewBox = tuple[float, float, float, float]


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


def local_svg(file: str, sha256: str) -> tuple[list[str], ViewBox]:
    """Path data and viewBox of a local SVG file; rejects what one glyph cannot hold."""
    source = SRC / file
    if not source.exists():
        raise SystemExit(f"{file} missing from assets-src/ (see assets-src/LICENSES.md)")
    data = source.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise SystemExit(f"Wrong SHA-256 sum of {file}: {digest}")
    root = ET.fromstring(data)
    if root.tag != f"{_SVG_NS}svg":
        raise SystemExit(f"{file}: the root element is not <svg>")
    if "transform" in root.attrib:
        raise SystemExit(f"{file}: transform on <svg>")
    numbers = root.get("viewBox", "").replace(",", " ").split()
    if len(numbers) != 4:
        raise SystemExit(f"{file}: missing or invalid viewBox")
    min_x, min_y, width, height = (float(n) for n in numbers)
    if width <= 0 or height <= 0:
        raise SystemExit(f"{file}: invalid viewBox")
    paths: list[str] = []
    for element in root.iter():
        if element is root:
            continue
        tag = element.tag.removeprefix(_SVG_NS)
        if tag in _IGNORED:
            continue
        if "transform" in element.attrib:
            raise SystemExit(f"{file}: transform on <{tag}>")
        if tag == "g":
            if element.attrib:
                raise SystemExit(f"{file}: <g> with attributes")
        elif tag == "path":
            # TrueType fills with the nonzero rule only, so paint attributes
            # (fill-rule, fill, stroke…) would give a different shape.
            extra = sorted(set(element.attrib) - {"d"})
            if extra:
                raise SystemExit(f"{file}: <path> with {', '.join(extra)} (pick another file)")
            d = element.get("d")
            if not d:
                raise SystemExit(f"{file}: <path> without d")
            paths.append(d)
        else:
            raise SystemExit(f"{file}: <{tag}> is not a path")
    if not paths:
        raise SystemExit(f"{file}: no <path>")
    return paths, (min_x, min_y, width, height)


def glyph(paths: list[str], view_box: ViewBox):
    pen = TTGlyphPen(None)
    min_x, min_y, width, height = view_box
    side = max(width, height)
    scale = LOGO_BOX / side
    # The logo is centered in the em (0..UPM) in both axes.
    margin_x = (UPM - LOGO_BOX * (width / side)) / 2
    margin_y = (UPM - LOGO_BOX * (height / side)) / 2
    # SVG has the y axis pointing down, the font up.
    transform = (scale, 0, 0, -scale, margin_x - min_x * scale, UPM - margin_y + min_y * scale)
    for d in paths:
        parse_path(d, TransformPen(Cu2QuPen(pen, 1.0, reverse_direction=True), transform))
    return pen.glyph()


def main() -> None:
    paths = svg_paths(package())
    codes = {**BRANDS, **{name: code for name, (_, _, code) in LOCAL_SVGS.items()}}
    if len(codes) != len(BRANDS) + len(LOCAL_SVGS) or len(set(codes.values())) != len(codes):
        raise SystemExit("Duplicate glyph name or code point")
    names = [".notdef", *codes]
    empty = TTGlyphPen(None)
    glyphs = {".notdef": empty.glyph()}
    for slug, path in paths.items():
        glyphs[slug] = glyph([path.decode("ascii")], SIMPLE_ICONS_VIEWBOX)
    for name, (file, sha256, _) in LOCAL_SVGS.items():
        glyphs[name] = glyph(*local_svg(file, sha256))

    builder = FontBuilder(UPM, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({code: name for name, code in codes.items()})
    builder.setupGlyf(glyphs)
    # Left side bearing equal to the glyph's xMin, otherwise font readers shift the outline.
    metrics = {".notdef": (0, 0)}
    for name in codes:
        metrics[name] = (UPM, min(x for x, _ in glyphs[name].coordinates))
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=ASCENT, descent=DESCENT)
    builder.setupNameTable({"familyName": "Zerknij Brands", "styleName": "Regular"})
    builder.setupOS2(
        sTypoAscender=ASCENT, sTypoDescender=DESCENT, usWinAscent=ASCENT, usWinDescent=-DESCENT
    )
    builder.setupPost()
    # Fixed timestamps, so the font file is the same on every run.
    builder.font["head"].created = builder.font["head"].modified = 0
    builder.font.recalcTimestamp = False
    builder.save(SRC / "ds-brands.ttf")

    lines = [f"{name} {code:x}\n" for name, code in codes.items()]
    (SRC / "ds-brands.codepoints").write_text("".join(lines), encoding="ascii")
    print(f"Done: {SRC / 'ds-brands.ttf'}")


if __name__ == "__main__":
    main()
