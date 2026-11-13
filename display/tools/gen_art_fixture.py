"""Generates test cover art in tests/fixtures/ (tasks 11 and E3).

Run from the repo directory:

    uv run --no-project --with pillow==11.3.0 tools/gen_art_fixture.py

art_baseline.jpg (task 11):
A custom image (nothing downloaded from the network): 640×640 like Spotify
cover art, a diagonal gradient, a yellow circle with a dark center and light
stripes in the top left corner.
Baseline JPEG (not progressive, TJpgDec does not decode progressive ones),
quality 85, 4:2:0 subsampling. The file is in the repo, so tests do not need Python.

art_<w>x<h>.jpg (task E3, tests/test_art.c): custom images with dimensions
unusual for MCUs (blocks clipped at the right and bottom edges), with different
chroma subsampling (4:4:4, 4:2:2, 4:2:0, i.e. MCU 8×8, 16×8, 16×16).
A gradient, circles and thin stripes (different values within the averaging area),
quality 75, baseline JPEG. The script reproduces all the files byte for byte.

Note: only with Pillow 11.3.0. A different version (a different libjpeg) will change the bytes of the files,
including art_baseline.jpg, and then also the CRC-32 sums in tests/test_art.c and the
player snapshots (w_player*, w_screen_music, layout_default_music) in tests/snapshots.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 640
OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "art_baseline.jpg"


def main() -> None:
    img = Image.new("RGB", (SIZE, SIZE))
    px = img.load()
    for y in range(SIZE):
        for x in range(SIZE):
            t = (x + y) / (2 * (SIZE - 1))
            px[x, y] = (
                int(38 + (233 - 38) * t),
                int(52 + (110 - 52) * t),
                int(120 + (64 - 120) * t),
            )
    draw = ImageDraw.Draw(img)
    draw.ellipse((150, 150, 490, 490), fill=(250, 214, 120))
    draw.ellipse((270, 270, 370, 370), fill=(40, 34, 30))
    for i in range(6):
        y0 = 40 + i * 18
        draw.rectangle((40, y0, 40 + 220 - i * 30, y0 + 8), fill=(255, 250, 243))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT, "JPEG", quality=85, progressive=False, optimize=False, subsampling=2)


# (width, height, Pillow subsampling: 0 = 4:4:4, 1 = 4:2:2, 2 = 4:2:0)
TEST_IMAGES = [
    (241, 240, 0),
    (640, 427, 2),
    (1024, 1024, 1),
    (200, 200, 2),
    (400, 120, 2),
    (100, 330, 0),
]


def test_image(w: int, h: int, subsampling: int) -> None:
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = (
                (x * 255) // max(w - 1, 1),
                (y * 255) // max(h - 1, 1),
                ((x + y) * 255) // max(w + h - 2, 1),
            )
    draw = ImageDraw.Draw(img)
    draw.ellipse((w // 5, h // 5, w * 4 // 5, h * 4 // 5), fill=(250, 214, 120))
    draw.ellipse((w * 2 // 5, h * 2 // 5, w * 3 // 5, h * 3 // 5), fill=(40, 34, 30))
    # Stripes only in the corners (up to 160 px), so that large files stay small.
    for i in range(0, min(w, 160), 7):
        draw.line((i, 0, i, min(h // 6, 80)), fill=(255, 250, 243))
    for i in range(h - min(h, 160), h, 5):
        draw.line((w - min(w // 6, 80), i, w - 1, i), fill=(10, 20, 200))
    out = OUT.parent / f"art_{w}x{h}.jpg"
    img.save(out, "JPEG", quality=75, progressive=False, optimize=False, subsampling=subsampling)


if __name__ == "__main__":
    main()
    for spec in TEST_IMAGES:
        test_image(*spec)
