"""The layout editor's widget pictures (`settings_ui/widgets/`, `tools/widget_images.py`): one
committed JPEG per job of the current catalog, no more, each the size of its cells on the board."""

import json
from pathlib import Path
from typing import Literal

import pytest
from PIL import Image
from pydantic import BaseModel

from tools import widget_images
from zerknij.catalog import full_catalog
from zerknij.core.modules import WidgetSpec
from zerknij.settings.layout_editor import GENERIC_WIDGETS
from zerknij.settings.static import settings_ui_dir

WIDGETS = Path(str(settings_ui_dir())) / "widgets"


def _index() -> dict[str, object]:
    index: dict[str, object] = json.loads((WIDGETS / "index.json").read_text(encoding="utf-8"))
    return index


def test_files_equal_the_job_list() -> None:
    files = {path.name for path in WIDGETS.iterdir()}
    jobs = {job["file"] for job in widget_images.jobs()}
    assert files - {"index.json"} == jobs


def test_index_names_every_job_with_its_cells() -> None:
    index = _index()
    assert index["cell"] == [118, 82]
    assert index["gap"] == 12
    assert index["images"] == {Path(job["file"]).stem: job["size"] for job in widget_images.jobs()}


def test_every_picture_is_a_jpeg_of_its_cells() -> None:
    index = _index()
    cell = index["cell"]
    gap = index["gap"]
    images = index["images"]
    assert isinstance(cell, list) and isinstance(gap, int) and isinstance(images, dict)
    for stem, (w, h) in images.items():
        with Image.open(WIDGETS / f"{stem}.jpg") as picture:
            assert picture.format == "JPEG", stem
            assert picture.size == (w * cell[0] + (w - 1) * gap, h * cell[1] + (h - 1) * gap), stem


def test_jobs_cover_every_type_option_value_and_size() -> None:
    jobs = widget_images.jobs()
    widgets = full_catalog().widgets
    assert {job["type"] for job in jobs} == set(widgets)
    assert len({job["file"] for job in jobs}) == len(jobs)
    messenger = {job["file"] for job in jobs if job["type"] == "messenger"}
    spec = widgets["messenger"]
    sizes = (spec.max_size[0] - spec.min_size[0] + 1) * (spec.max_size[1] - spec.min_size[1] + 1)
    assert len(messenger) == 2 * sizes
    assert {"messenger-messenger_3x1.jpg", "messenger-whatsapp_6x4.jpg"} <= messenger
    assert "cpu_2x2.jpg" in {job["file"] for job in jobs}


def test_generic_widgets_use_their_sample_topic_without_naming_it() -> None:
    jobs = [job for job in widget_images.jobs() if job["type"] in GENERIC_WIDGETS]
    assert {job["type"] for job in jobs} == set(GENERIC_WIDGETS)
    for job in jobs:
        topic = widget_images.GENERIC_SAMPLE_TOPICS[job["type"]]
        assert job["options"] == {"topic": topic}
        assert job["topics"] == [f"view.{topic}.{job['type']}"]
        assert job["file"].startswith(f"{job['type']}_")


def test_job_topics_are_the_widgets_own() -> None:
    by_file = {job["file"]: job for job in widget_images.jobs()}
    assert by_file["agent_usage-codex_3x2.jpg"]["topics"] == ["codex_usage"]
    assert by_file["agent_usage-codex_3x2.jpg"]["options"] == {"agent": "codex"}
    assert sorted(by_file["chats_3x2.jpg"]["topics"]) == ["chat", "discord"]


def test_a_widget_with_two_options_names_values_in_field_order() -> None:
    class Options(BaseModel):
        first: Literal["a", "b"] = "a"
        second: Literal["x", "y"] = "x"

    spec = WidgetSpec(
        type="demo",
        topics=lambda options: ("demo",),
        min_size=(1, 1),
        max_size=(1, 2),
        options=Options,
    )
    files = [job["file"] for job in widget_images.jobs({"demo": spec})]
    assert files == [
        "demo-a-x_1x1.jpg",
        "demo-a-x_1x2.jpg",
        "demo-a-y_1x1.jpg",
        "demo-a-y_1x2.jpg",
        "demo-b-x_1x1.jpg",
        "demo-b-x_1x2.jpg",
        "demo-b-y_1x1.jpg",
        "demo-b-y_1x2.jpg",
    ]


def test_every_generic_widget_has_a_sample_topic() -> None:
    assert set(widget_images.GENERIC_SAMPLE_TOPICS) == set(GENERIC_WIDGETS)


# --- writing the pictures (a fake `Draw` instead of the display's program) ---------------------


def _job(stem: str, size: tuple[int, int]) -> widget_images.Job:
    return widget_images.Job(
        type="demo", options={}, size=list(size), topics=["demo"], file=f"{stem}.jpg"
    )


def _drawing(
    sizes: dict[str, tuple[int, int]], color: tuple[int, int, int] = (10, 20, 30)
) -> widget_images.Draw:
    """Writes a PNG of the given pixel size per job stem (the board's size when not listed)."""

    def draw(jobs_file: Path, work: Path) -> None:
        for job in json.loads(jobs_file.read_text(encoding="utf-8")):
            stem = Path(job["file"]).stem
            size = sizes.get(stem, widget_images.pixel_size((job["size"][0], job["size"][1])))
            Image.new("RGBA", size, (*color, 255)).save(work / f"{stem}.png")

    return draw


def test_write_puts_pictures_and_index(tmp_path: Path) -> None:
    out = tmp_path / "widgets"
    jobs = [_job("demo_1x1", (1, 1)), _job("demo_2x1", (2, 1))]
    widget_images.write(jobs, _drawing({}), out)
    assert {path.name for path in out.iterdir()} == {"demo_1x1.jpg", "demo_2x1.jpg", "index.json"}
    with Image.open(out / "demo_2x1.jpg") as picture:
        assert picture.format == "JPEG" and picture.size == (248, 82)
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    assert index["images"] == {"demo_1x1": [1, 1], "demo_2x1": [2, 1]}


def test_a_wrong_size_writes_nothing(tmp_path: Path) -> None:
    out = tmp_path / "widgets"
    widget_images.write([_job("demo_1x1", (1, 1))], _drawing({}), out)
    before = {path.name: path.read_bytes() for path in out.iterdir()}
    jobs = [_job("demo_1x1", (1, 1)), _job("demo_2x1", (2, 1))]
    with pytest.raises(ValueError, match="demo_2x1"):
        # The first picture is right (in another colour), the second is not: neither is written.
        widget_images.write(jobs, _drawing({"demo_2x1": (5, 5)}, (200, 100, 0)), out)
    assert {path.name: path.read_bytes() for path in out.iterdir()} == before


def test_only_pictures_of_the_previous_index_are_removed(tmp_path: Path) -> None:
    out = tmp_path / "widgets"
    widget_images.write([_job("demo_1x1", (1, 1)), _job("demo_2x1", (2, 1))], _drawing({}), out)
    (out / "mine.jpg").write_bytes(b"not a picture of the index")
    widget_images.write([_job("demo_1x1", (1, 1))], _drawing({}), out)
    assert {path.name for path in out.iterdir()} == {"demo_1x1.jpg", "mine.jpg", "index.json"}


def test_a_directory_without_an_index_is_refused(tmp_path: Path) -> None:
    out = tmp_path / "elsewhere"
    out.mkdir()
    (out / "photo.jpg").write_bytes(b"keep me")
    with pytest.raises(ValueError, match=r"without index\.json"):
        widget_images.write([_job("demo_1x1", (1, 1))], _drawing({}), out)
    assert {path.name for path in out.iterdir()} == {"photo.jpg"}
