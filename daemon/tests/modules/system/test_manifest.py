"""Manifest of the system module, asserted field by field."""

import pytest
from pydantic import ValidationError

from zerknij.core.modules import TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.system import MODULE
from zerknij.modules.system.config import SYSTEM_SECTION, SystemConfig
from zerknij.modules.system.source import SystemData
from zerknij.platform.base import Capability


def test_manifest() -> None:
    assert MODULE.id == "system"
    assert MODULE.name == "Komputer"
    assert MODULE.section is SYSTEM_SECTION
    assert SYSTEM_SECTION.id == "system"
    assert SYSTEM_SECTION.model is SystemConfig
    assert SYSTEM_SECTION.default_enabled is True
    assert SYSTEM_SECTION.secrets_model is None
    assert MODULE.topics == (TopicSpec("system", SystemData, lock="hidden", volatile=True),)
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset({Capability.SystemStats})
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()


def test_section_has_no_settings() -> None:
    assert SystemConfig.model_fields == {}
    with pytest.raises(ValidationError):
        SystemConfig.model_validate({"interval_s": 5})


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES
