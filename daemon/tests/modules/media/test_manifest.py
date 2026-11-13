"""Manifest of the media module, asserted field by field."""

from zerknij.core.modules import DefaultPlacement, TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.media import MODULE
from zerknij.modules.media.config import MEDIA_SECTION, MediaConfig
from zerknij.modules.media.source import MediaData
from zerknij.platform.base import Capability


def test_manifest() -> None:
    assert MODULE.id == "media"
    assert MODULE.name == "Muzyka"
    assert MODULE.section is MEDIA_SECTION
    assert MEDIA_SECTION.id == "media"
    assert MEDIA_SECTION.model is MediaConfig
    assert MEDIA_SECTION.default_enabled is True
    assert MEDIA_SECTION.secrets_model is None
    assert MODULE.topics == (TopicSpec("media", MediaData, lock="hidden"),)
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset({Capability.MediaControl})
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES


def test_manifest_widgets() -> None:
    assert [
        (w.type, w.topics({}), w.min_size, w.max_size, w.options, w.defaults)
        for w in MODULE.widgets
    ] == [
        ("player", ("media",), (4, 3), (6, 4), None, (DefaultPlacement("music", 0),)),
    ]
