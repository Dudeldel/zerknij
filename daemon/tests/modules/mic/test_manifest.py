"""Manifest of the mic module, asserted field by field."""

import pytest
from pydantic import ValidationError

from zerknij.core.modules import DefaultPlacement, TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.mic import MODULE
from zerknij.modules.mic.config import MIC_SECTION, MicConfig
from zerknij.modules.mic.source import MicData
from zerknij.platform.base import Capability


def test_manifest() -> None:
    assert MODULE.id == "mic"
    assert MODULE.name == "Mikrofon"
    assert MODULE.section is MIC_SECTION
    assert MIC_SECTION.id == "mic"
    assert MIC_SECTION.model is MicConfig
    assert MIC_SECTION.default_enabled is True
    assert MIC_SECTION.secrets_model is None
    assert MODULE.topics == (TopicSpec("mic", MicData, lock="hidden"),)
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset({Capability.Microphone})
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()


def test_section_has_no_settings() -> None:
    assert MicConfig.model_fields == {}
    with pytest.raises(ValidationError):
        MicConfig.model_validate({"muted": True})


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES


def test_manifest_widgets() -> None:
    assert [
        (w.type, w.topics({}), w.min_size, w.max_size, w.options, w.defaults)
        for w in MODULE.widgets
    ] == [
        ("mic", ("mic",), (2, 1), (6, 1), None, (DefaultPlacement("music", 1),)),
    ]
