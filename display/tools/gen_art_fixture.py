"""Generuje okładki testowe w tests/fixtures/ (zadania 11 i E3).

Uruchamianie z katalogu repo:

    uv run --no-project --with pillow==11.3.0 tools/gen_art_fixture.py

art_baseline.jpg (zadanie 11):
Obraz własny (bez pobierania z sieci): 640×640 jak okładki Spotify, ukośny
gradient, żółte koło z ciemnym środkiem i jasne pasy w lewym górnym rogu.
JPEG bazowy (nie progresywny, TJpgDec progresywnych nie dekoduje), jakość 85,
próbkowanie 4:2:0. Plik jest w repo, więc testy nie potrzebują Pythona.

art_<w>x<h>.jpg (zadanie E3, tests/test_art.c): obrazy własne o wymiarach
nietypowych dla MCU (bloki przycięte na prawej i dolnej krawędzi), z różnym
próbkowaniem chrominancji (4:4:4, 4:2:2, 4:2:0, czyli MCU 8×8, 16×8, 16×16).
Gradient, koła i cienkie pasy (różne wartości w obrębie obszaru uśredniania),
jakość 75, JPEG bazowy. Skrypt odtwarza wszystkie pliki bajt w bajt.

Uwaga: tylko z Pillow 11.3.0. Inna wersja (inny libjpeg) zmieni bajty plików,
w tym art_baseline.jpg, a wtedy też sumy CRC-32 w tests/test_art.c i zrzuty
ekranu Muzyka (scr_music*) w tests/snapshots.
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


# (szerokość, wysokość, próbkowanie Pillow: 0 = 4:4:4, 1 = 4:2:2, 2 = 4:2:0)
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
    # Pasy tylko w rogach (do 160 px), żeby duże pliki zostały małe.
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
