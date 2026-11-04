"""`tools/tray_icons.py` and the two committed tray icons."""

from pathlib import Path

import pytest
from PIL import Image

from tools import tray_icons

ICONS = Path(__file__).resolve().parents[2] / "src" / "zerknij" / "modules" / "tray" / "icons"
STATES = {"ok.ico": tray_icons.OK_COLOR, "error.ico": tray_icons.ERROR_COLOR}


def _frames(path: Path) -> dict[int, Image.Image]:
    """Every image of an `.ico`, by edge length, as RGBA."""
    with Image.open(path) as ico:
        assert ico.format == "ICO"
        sizes = sorted(ico.info["sizes"])
        frames = {}
        for width, height in sizes:
            ico.size = (width, height)
            frames[width] = ico.convert("RGBA")
            assert height == width
        return frames


@pytest.mark.parametrize("name", sorted(STATES))
def test_committed_icons_hold_the_four_sizes(name: str) -> None:
    with Image.open(ICONS / name) as ico:
        assert ico.format == "ICO"
        assert sorted(ico.info["sizes"]) == [(16, 16), (20, 20), (24, 24), (32, 32)]


@pytest.mark.parametrize("name", sorted(STATES))
def test_committed_icon_colours(name: str) -> None:
    color = STATES[name]
    for size, image in _frames(ICONS / name).items():
        mid = size // 2
        r, g, b, a = image.getpixel((2, mid))
        assert a >= 250, size
        assert all(abs(got - want) <= 8 for got, want in zip((r, g, b), color, strict=True)), size
        # The "Z" is white: some pixel near the centre is.
        near = [
            image.getpixel((x, y))
            for x in range(mid - size // 4, mid + size // 4)
            for y in range(mid - size // 4, mid + size // 4)
        ]
        assert any(p[0] >= 245 and p[1] >= 245 and p[2] >= 245 and p[3] >= 250 for p in near), size
        # Outside the circle the icon is transparent.
        for corner in ((0, 0), (size - 1, 0), (0, size - 1), (size - 1, size - 1)):
            assert image.getpixel(corner)[3] == 0, (size, corner)


PNGS = {"zerknij-ok.png": tray_icons.OK_COLOR, "zerknij-error.png": tray_icons.ERROR_COLOR}


@pytest.mark.parametrize("name", sorted(PNGS))
def test_committed_pngs_size_and_mode(name: str) -> None:
    with Image.open(ICONS / name) as png:
        assert png.format == "PNG"
        assert png.size == (tray_icons.PNG_SIZE, tray_icons.PNG_SIZE) == (44, 44)
        assert png.mode == "RGBA"


@pytest.mark.parametrize("name", sorted(PNGS))
def test_committed_png_colours(name: str) -> None:
    color = PNGS[name]
    with Image.open(ICONS / name) as png:
        image = png.convert("RGBA")
    size = image.width
    mid = size // 2
    r, g, b, a = image.getpixel((2, mid))
    assert a >= 250
    assert all(abs(got - want) <= 8 for got, want in zip((r, g, b), color, strict=True))
    near = [
        image.getpixel((x, y))
        for x in range(mid - size // 4, mid + size // 4)
        for y in range(mid - size // 4, mid + size // 4)
    ]
    assert any(p[0] >= 245 and p[1] >= 245 and p[2] >= 245 and p[3] >= 250 for p in near)
    for corner in ((0, 0), (size - 1, 0), (0, size - 1), (size - 1, size - 1)):
        assert image.getpixel(corner)[3] == 0, corner


@pytest.mark.skipif(not tray_icons.DEFAULT_FONT.is_file(), reason="Inter SemiBold is git-ignored")
def test_main_writes_icons_and_pngs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "icons"
    monkeypatch.setattr(tray_icons, "ICONS_DIR", target)
    assert tray_icons.main(["--font", str(tray_icons.DEFAULT_FONT)]) == 0
    assert sorted(p.name for p in target.iterdir()) == [
        "error.ico",
        "ok.ico",
        "zerknij-error.png",
        "zerknij-ok.png",
    ]
    for name in PNGS:
        with Image.open(target / name) as png:
            assert png.size == (44, 44)
            assert png.mode == "RGBA"
    with Image.open(target / "ok.ico") as ico:
        assert sorted(ico.info["sizes"]) == [(16, 16), (20, 20), (24, 24), (32, 32)]


@pytest.mark.skipif(not tray_icons.DEFAULT_FONT.is_file(), reason="Inter SemiBold is git-ignored")
def test_render_uses_the_size() -> None:
    for size in tray_icons.SIZES:
        image = tray_icons.render(tray_icons.DEFAULT_FONT, tray_icons.OK_COLOR, size)
        assert image.size == (size, size)
        assert image.mode == "RGBA"


def test_missing_font_message(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    font = tmp_path / "nope.ttf"
    assert tray_icons.main(["--font", str(font)]) == 1
    assert capsys.readouterr().err.strip() == (
        f"Brak fontu {font}: Inter 4.1, extras/ttf/Inter-SemiBold.ttf (display/assets-src/LICENSES.md)"
    )
