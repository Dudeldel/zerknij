"""Manifest of the browser module, asserted field by field."""

import pytest
from pydantic import ValidationError

from zerknij.contracts.browser import BROWSER_TABS, MEET_JOIN, URL_OPENER
from zerknij.core.modules import DefaultPlacement, EventSpec, TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.browser import MODULE, MessengerOptions
from zerknij.modules.browser.config import BROWSER_SECTION, BrowserConfig
from zerknij.modules.browser.messengers import MessengersData, _messengers_count
from zerknij.modules.browser.setup import BROWSER_SETUP
from zerknij.platform import Capability


def test_manifest() -> None:
    assert MODULE.id == "browser"
    assert MODULE.name == "Przeglądarka"
    assert MODULE.section is BROWSER_SECTION
    assert BROWSER_SECTION.id == "browser"
    assert BROWSER_SECTION.model is BrowserConfig
    assert BROWSER_SECTION.default_enabled is True
    assert BROWSER_SECTION.secrets_model is None
    assert MODULE.topics == (
        TopicSpec("messengers", MessengersData, lock="counter", count=_messengers_count),
    )
    assert MODULE.events == (EventSpec("meet.autojoin_failed"),)
    assert MODULE.requires_platform == frozenset({Capability.AppLauncher})
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == (URL_OPENER, BROWSER_TABS, MEET_JOIN)
    assert MODULE.requires == ()
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()
    assert MODULE.setup is BROWSER_SETUP


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES


def test_manifest_widgets() -> None:
    (widget,) = MODULE.widgets
    assert widget.type == "messenger"
    assert widget.topics({"app": "whatsapp"}) == ("messengers",)
    assert (widget.min_size, widget.max_size) == ((3, 1), (6, 4))
    assert widget.options is MessengerOptions
    assert widget.defaults == (
        DefaultPlacement("comm", 2, {"app": "messenger"}),
        DefaultPlacement("comm", 3, {"app": "whatsapp"}),
    )
    assert MessengerOptions(app="whatsapp").app == "whatsapp"
    with pytest.raises(ValidationError):
        MessengerOptions(app="signal")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        MessengerOptions(app="messenger", extra=1)  # type: ignore[call-arg]
