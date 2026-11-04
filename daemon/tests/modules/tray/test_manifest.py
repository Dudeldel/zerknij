"""Manifest of the tray module, asserted field by field."""

import sys

import pytest
from pydantic import ValidationError

from tests.helpers.texts import pl
from zerknij.config import config_from_raw
from zerknij.contracts.desktop import DESKTOP_SHELL
from zerknij.core.loader import resolve
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.tray import MODULE
from zerknij.modules.tray.config import TRAY_SECTION, TrayConfig
from zerknij.platform.base import Capability

if sys.platform == "linux":
    from zerknij.platform.linux import linux_platform


def test_manifest() -> None:
    assert MODULE.id == "tray"
    assert MODULE.name == "Ikona w zasobniku"
    assert MODULE.section is TRAY_SECTION
    assert TRAY_SECTION.id == "tray"
    assert TRAY_SECTION.model is TrayConfig
    assert TRAY_SECTION.default_enabled is True
    assert TRAY_SECTION.secrets_model is None
    assert MODULE.topics == ()
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset({Capability.TrayIcon})
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == (DESKTOP_SHELL,)
    assert MODULE.commands == ()
    assert MODULE.setup is None


def test_section_has_no_settings() -> None:
    assert TrayConfig.model_fields == {}
    with pytest.raises(ValidationError):
        TrayConfig.model_validate({"icon": "red"})


def test_registered_last() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert BUILTIN_MODULES[-1] is MODULE


@pytest.mark.linux_only
def test_disabled_on_linux_with_ok_reason() -> None:
    config = config_from_raw({}, source="config.yaml")
    resolution = resolve(BUILTIN_MODULES, config, linux_platform())
    assert MODULE not in resolution.enabled
    [disabled] = [d for d in resolution.disabled if d.module is MODULE]
    assert disabled.ok is True
    assert pl(disabled.reason) == "Wymaga TrayIcon, niedostępne na tej platformie"
