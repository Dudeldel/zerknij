"""The layout editor's widget pictures (`settings_ui/widgets/`, `tools/widget_images.py`): one
committed JPEG per job of the current catalog, no more, each the size of its cells on the board."""

import json
from pathlib import Path
from typing import Literal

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
