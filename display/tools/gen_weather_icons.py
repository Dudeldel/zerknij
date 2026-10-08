"""Generuje ikony pogody (Meteocons, MIT) jako PNG w tablicach C.

Uruchamianie z katalogu repo:

    uv run --no-project --with cairosvg==2.9.1 tools/gen_weather_icons.py

Pobiera paczkę npm @bybas/weather-icons@2.0.0 do assets-src/ (paczka nie
trafia do repo), zamienia production/fill/all/<nazwa>.svg na PNG 64 i 128 px
(z ciemniejszym obrysem chmur, CLOUD_STROKE) i zapisuje
src/assets/weather/<nazwa>.c (dwa lv_image_dsc_t z PNG dekodowanym
przez LodePNG z pamięci) oraz src/assets/weather/ds_weather_images.h.
Wygenerowane pliki są w repo, więc budowanie nie potrzebuje Pythona ani sieci.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
import urllib.request
from pathlib import Path

import cairosvg

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets-src"
OUT = ROOT / "src" / "assets" / "weather"

PACKAGE_URL = "https://registry.npmjs.org/@bybas/weather-icons/-/weather-icons-2.0.0.tgz"
PACKAGE_FILE = SRC / "bybas-weather-icons-2.0.0.tgz"
PACKAGE_SHA256 = "253a95053f54bd85f5274c66f36707d76ab1f93af24f026832be27ce6c8642f9"
SVG_DIR = "package/production/fill/all"

# Ikony używane przez ds_weather_icon (grupy kodów WMO w ds_weather_icons.c).
ICONS = [
    "clear-day",
    "clear-night",
    "partly-cloudy-day",
    "partly-cloudy-night",
    "overcast",
    "fog",
    "drizzle",
    "rain",
    "snow",
    "thunderstorms-rain",
    "not-available",
]
SIZES = [64, 128]

# Obrys chmur Meteocons (#e6effc) prawie znika na jasnym tle kart (#fffaf3),
# więc dostaje odrobinę ciemniejszy, nadal miękki kolor.
CLOUD_STROKE = (b'stroke="#e6effc"', b'stroke="#c3d0e3"')
# Ikony z chmurą: brak w nich koloru obrysu znaczy, że paczka się zmieniła.
CLOUD_ICONS = {
    "partly-cloudy-day",
    "partly-cloudy-night",
    "overcast",
    "fog",
    "drizzle",
    "rain",
    "snow",
    "thunderstorms-rain",
}


def c_name(icon: str, size: int) -> str:
    return f"ds_wi_{icon.replace('-', '_')}_{size}"


def fetch_package() -> bytes:
    if not PACKAGE_FILE.exists():
        SRC.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(PACKAGE_URL, timeout=60) as resp:
            PACKAGE_FILE.write_bytes(resp.read())
    data = PACKAGE_FILE.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != PACKAGE_SHA256:
        raise SystemExit(f"Zła suma SHA-256 {PACKAGE_FILE.name}: {digest}")
    return data


def read_svgs(package: bytes) -> dict[str, bytes]:
    svgs: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(package), mode="r:gz") as tar:
        for icon in ICONS:
            member = tar.extractfile(f"{SVG_DIR}/{icon}.svg")
            if member is None:
                raise SystemExit(f"Brak {icon}.svg w paczce")
            svgs[icon] = member.read()
    return svgs


def c_array(data: bytes) -> str:
    lines = []
    for i in range(0, len(data), 16):
        chunk = data[i : i + 16]
        lines.append("    " + ", ".join(f"0x{b:02x}" for b in chunk) + ",")
    return "\n".join(lines)


def write_icon(icon: str, svg: bytes) -> None:
    if icon in CLOUD_ICONS and CLOUD_STROKE[0] not in svg:
        raise SystemExit(f"{icon}.svg bez obrysu chmury {CLOUD_STROKE[0].decode()}")
    svg = svg.replace(*CLOUD_STROKE)
    parts = [
        f"/* Ikona pogody {icon} (Meteocons, MIT): PNG {' i '.join(map(str, SIZES))} px.",
        " * Plik generowany przez tools/gen_weather_icons.py, nie edytować ręcznie. */",
        "",
        '#include "ds_weather_images.h"',
        "",
    ]
    for size in SIZES:
        png = cairosvg.svg2png(bytestring=svg, output_width=size, output_height=size)
        name = c_name(icon, size)
        parts += [
            f"static const uint8_t {name}_png[] = {{",
            c_array(png),
            "};",
            "",
            f"const lv_image_dsc_t {name} = {{",
            "    .header = {",
            "        .magic = LV_IMAGE_HEADER_MAGIC,",
            "        .cf = LV_COLOR_FORMAT_RAW_ALPHA,",
            f"        .w = {size},",
            f"        .h = {size},",
            "    },",
            f"    .data_size = sizeof({name}_png),",
            f"    .data = {name}_png,",
            "};",
            "",
        ]
    (OUT / f"{icon.replace('-', '_')}.c").write_text("\n".join(parts))


def write_header() -> None:
    lines = [
        "/*",
        " * Ikony pogody (Meteocons, MIT) jako PNG w pamięci, dekodowane przez LodePNG.",
        " * Plik generowany przez tools/gen_weather_icons.py, nie edytować ręcznie.",
        " */",
        "#ifndef DS_WEATHER_IMAGES_H",
        "#define DS_WEATHER_IMAGES_H",
        "",
        '#include "lvgl.h"',
        "",
    ]
    for icon in ICONS:
        for size in SIZES:
            lines.append(f"extern const lv_image_dsc_t {c_name(icon, size)};")
    lines += ["", "#endif /* DS_WEATHER_IMAGES_H */", ""]
    (OUT / "ds_weather_images.h").write_text("\n".join(lines))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    svgs = read_svgs(fetch_package())
    for icon, svg in svgs.items():
        write_icon(icon, svg)
    write_header()
    print(f"Gotowe: {OUT}")


if __name__ == "__main__":
    main()
