"""Render the tray icons `ok.ico`, `error.ico`, `zerknij-ok.png` and `zerknij-error.png` (a white
"Z" on a circle).

Run on a development machine, not by the build or the daemon; the four files are committed:

    uv run python tools/tray_icons.py [--font PATH]

Each size is drawn on its own at `size * SUPERSAMPLE` and reduced with Lanczos, so the small
sizes keep a crisp edge; the `.ico` holds exactly the four images (`append_images`), not one
image scaled by the ICO writer. The `.png` files (Linux StatusNotifierItem, `IconName`) are one
`PNG_SIZE` render each; their names start with `zerknij-`, since the GNOME AppIndicator extension
looks an `IconName` up in the icon themes before `IconThemePath` (Humanity has an `error` icon).
"""

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SIZES = (16, 20, 24, 32)
PNG_SIZE = 44
OK_COLOR = (0xE0, 0x66, 0x2B)  # DS_C_ACCENT in display/src/ui/ds_theme.h
ERROR_COLOR = (0xD9, 0x3B, 0x3B)  # DS_C_DANGER
SUPERSAMPLE = 4
# Height of the glyph's ink box relative to the circle's height.
GLYPH_HEIGHT = 0.7

REPO = Path(__file__).resolve().parents[2]
DEFAULT_FONT = REPO / "display" / "assets-src" / "Inter-SemiBold.ttf"
ICONS_DIR = Path(__file__).resolve().parents[1] / "src" / "zerknij" / "modules" / "tray" / "icons"


def _glyph_font(font: Path, height: int) -> ImageFont.FreeTypeFont:
    """The font sized so that the ink box of "Z" is `height` pixels tall."""
    probe = ImageFont.truetype(str(font), 100)
    _, top, _, bottom = probe.getbbox("Z", anchor="ls")
    return ImageFont.truetype(str(font), max(1, round(100 * height / (bottom - top))))


def render(font: Path, color: tuple[int, int, int], size: int) -> Image.Image:
    """One RGBA image of `size` x `size` pixels, transparent outside the circle."""
    big = size * SUPERSAMPLE
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((0, 0, big - 1, big - 1), fill=(*color, 255))
    glyph = _glyph_font(font, round(big * GLYPH_HEIGHT))
    left, top, right, bottom = draw.textbbox((0, 0), "Z", font=glyph, anchor="ls")
    # Centre the ink box (not the advance box) on the circle.
    x = (big - (right - left)) / 2 - left
    y = (big - (bottom - top)) / 2 - top
    draw.text((x, y), "Z", font=glyph, fill=(255, 255, 255, 255), anchor="ls")
    return image.resize((size, size), Image.Resampling.LANCZOS)


def write_icon(font: Path, color: tuple[int, int, int], target: Path) -> None:
    """Write an `.ico` with one image per entry of `SIZES`."""
    images = [render(font, color, size) for size in SIZES]
    largest = images[-1]
    largest.save(
        target,
        format="ICO",
        sizes=[(size, size) for size in SIZES],
        append_images=images[:-1],
    )


def write_png(font: Path, color: tuple[int, int, int], target: Path) -> None:
    """Write one `PNG_SIZE` x `PNG_SIZE` RGBA render."""
    render(font, color, PNG_SIZE).save(target, format="PNG")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render the tray icons (.ico and .png).")
    parser.add_argument("--font", type=Path, default=DEFAULT_FONT, help="Inter SemiBold TTF")
    args = parser.parse_args(argv)
    font: Path = args.font
    if not font.is_file():
        print(
            f"Brak fontu {font}: Inter 4.1, extras/ttf/Inter-SemiBold.ttf "
            "(display/assets-src/LICENSES.md)",
            file=sys.stderr,
        )
        return 1
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    write_icon(font, OK_COLOR, ICONS_DIR / "ok.ico")
    write_icon(font, ERROR_COLOR, ICONS_DIR / "error.ico")
    write_png(font, OK_COLOR, ICONS_DIR / "zerknij-ok.png")
    write_png(font, ERROR_COLOR, ICONS_DIR / "zerknij-error.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
