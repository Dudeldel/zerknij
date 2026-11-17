"""Pictures of the widgets for the settings panel's layout editor (layout editor plan, W1).

Run on a development machine after a widget type, its options, sizes or look change; the
pictures and `index.json` in `src/zerknij/settings_ui/widgets/` are committed:

    (cd ../display && cmake -B build-host -G Ninja -DDS_PLATFORM=host \
        && cmake --build build-host -j8 --target ds_widget_shots)
    uv run python tools/widget_images.py [--build ../display/build-host]

One job per widget type of the catalog, per combination of its `Literal` options' values and per
size from its minimum to its maximum. The display's `ds_widget_shots` (a host build program)
draws each job with the display's own code and sample data and writes a PNG of the widget's cell
rect; this tool checks every PNG's size before it writes anything, then writes them as JPEGs
(quality 85), removes the pictures of the previous `index.json` no job names any more and writes
`index.json` (the board's cell size and gap, and each picture's size in cells), which the panel
reads to keep the board's proportions. A non-empty output directory without `index.json` is
refused.
"""

import argparse
import itertools
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TypedDict

from PIL import Image

from zerknij.catalog import full_catalog
from zerknij.core.modules import WidgetSpec
from zerknij.settings.layout_editor import widget_options

DAEMON = Path(__file__).resolve().parents[1]
DEFAULT_BUILD = DAEMON.parent / "display" / "build-host"
WIDGETS_DIR = DAEMON / "src" / "zerknij" / "settings_ui" / "widgets"
INDEX = "index.json"
QUALITY = 85
# The board's layout grid (`ds_widget_rect` in display/src/ui/ds_widget.c): 6×4 cells of
# 118×82 px with 12 px between them.
CELL = (118, 82)
GAP = 12
# The generic widgets' sample source topic: the view the display's tests draw.
GENERIC_SAMPLE_TOPICS: Mapping[str, str] = {
    "list": "example",
    "value": "weather",
    "counter": "example",
}


class Job(TypedDict):
    type: str
    options: dict[str, str]
    size: list[int]
    topics: list[str]
    file: str


def file_name(widget_type: str, values: Sequence[str], size: tuple[int, int]) -> str:
    """`<type>[-<value>…]_<w>x<h>.jpg`, the values in the options model's field order."""
    return "-".join((widget_type, *values)) + f"_{size[0]}x{size[1]}.jpg"


def pixel_size(size: tuple[int, int]) -> tuple[int, int]:
    """The pixels of a widget of `size` cells on the board."""
    return (
        size[0] * CELL[0] + (size[0] - 1) * GAP,
        size[1] * CELL[1] + (size[1] - 1) * GAP,
    )


def _sizes(spec: WidgetSpec) -> list[tuple[int, int]]:
    return [
        (w, h)
        for w in range(spec.min_size[0], spec.max_size[0] + 1)
        for h in range(spec.min_size[1], spec.max_size[1] + 1)
    ]


def _option_sets(spec: WidgetSpec) -> list[tuple[dict[str, str], tuple[str, ...]]]:
    """Every combination of the `Literal` options' values with the values that name its
    picture; a generic widget's `topic` is its fixed sample topic and not in the name."""
    named: list[tuple[str, tuple[str, ...]]] = []
    fixed: dict[str, str] = {}
    for option in widget_options(spec):
        if option.values is None:
            fixed[option.name] = GENERIC_SAMPLE_TOPICS[spec.type]
        else:
            named.append((option.name, option.values))
    sets = []
    for values in itertools.product(*(choices for _, choices in named)):
        options = {**fixed, **{name: value for (name, _), value in zip(named, values, strict=True)}}
        sets.append((options, values))
    return sets


def jobs(widgets: Mapping[str, WidgetSpec] | None = None) -> list[Job]:
    """The job list of the catalog's widget types (default `full_catalog().widgets`)."""
    specs = full_catalog().widgets if widgets is None else widgets
    found: list[Job] = []
    for widget_type in sorted(specs):
        spec = specs[widget_type]
        for options, values in _option_sets(spec):
            topics = list(spec.topics(options))
            for size in _sizes(spec):
                found.append(
                    Job(
                        type=widget_type,
                        options=options,
                        size=list(size),
                        topics=topics,
                        file=file_name(widget_type, values, size),
                    )
                )
    return found


def index(job_list: Sequence[Job]) -> dict[str, object]:
    """`index.json`: the board's cell and gap in pixels, each picture's size in cells."""
    return {
        "cell": list(CELL),
        "gap": GAP,
        "images": {Path(job["file"]).stem: list(job["size"]) for job in job_list},
    }


# Draws a job list: `(jobs.json, out dir)`, one `<stem>.png` per job in the out dir.
Draw = Callable[[Path, Path], None]


def run_shots(shots: Path) -> Draw:
    """`Draw` through the display's `ds_widget_shots` program."""

    def draw(jobs_file: Path, work: Path) -> None:
        subprocess.run([str(shots), str(jobs_file), str(work)], check=True)

    return draw


def _previous_pictures(out: Path) -> set[str]:
    """The pictures the last run wrote into `out` (its `index.json`); a non-empty `out` without one
    is not a pictures directory and is refused (nothing there is deleted)."""
    if not out.exists():
        return set()
    listed = out / INDEX
    if not listed.is_file():
        if any(out.iterdir()):
            raise ValueError(f"{out}: not empty and without {INDEX}, refusing to write there")
        return set()
    images = json.loads(listed.read_text(encoding="utf-8")).get("images", {})
    return {f"{stem}.jpg" for stem in images}


def write(job_list: Sequence[Job], draw: Draw, out: Path) -> None:
    """Draw every job and write the pictures and the index into `out`. Every picture is checked
    before anything is written; the pictures of the previous index that no job names go."""
    previous = _previous_pictures(out)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "jobs.json").write_text(json.dumps(job_list), encoding="utf-8")
        draw(work / "jobs.json", work)
        for job in job_list:
            stem = Path(job["file"]).stem
            with Image.open(work / f"{stem}.png") as png:
                expected = pixel_size((job["size"][0], job["size"][1]))
                if png.size != expected:
                    raise ValueError(f"{stem}: {png.size} px, the board's cells give {expected}")
        out.mkdir(parents=True, exist_ok=True)
        for job in job_list:
            with Image.open(work / f"{Path(job['file']).stem}.png") as png:
                png.convert("RGB").save(out / job["file"], format="JPEG", quality=QUALITY)
    for stale in sorted(previous - {job["file"] for job in job_list}):
        (out / stale).unlink(missing_ok=True)
    (out / INDEX).write_text(
        json.dumps(index(job_list), indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draw the layout editor's widget pictures.")
    parser.add_argument(
        "--build", type=Path, default=DEFAULT_BUILD, help="the display's host build directory"
    )
    parser.add_argument("--out", type=Path, default=WIDGETS_DIR, help="where the pictures go")
    args = parser.parse_args(argv)
    shots: Path = args.build / "ds_widget_shots"
    if not shots.is_file():
        print(
            f"Brak {shots}: zbuduj wyświetlacz dla hosta (cmake --build <build> "
            "--target ds_widget_shots)",
            file=sys.stderr,
        )
        return 1
    job_list = jobs()
    write(job_list, run_shots(shots), args.out)
    print(f"{len(job_list)} obrazków w {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
