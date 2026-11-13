"""Manifest of the macros module, asserted field by field."""

from zerknij.contracts.atlassian import BRANCH_INFO, JIRA_SEARCH
from zerknij.contracts.browser import BROWSER_TABS
from zerknij.core.modules import DefaultPlacement, EventSpec, TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.macros import MODULE
from zerknij.modules.macros.config import MACROS_SECTION, MacrosSection
from zerknij.modules.macros.model import MacrosData
from zerknij.platform.base import Capability


def test_manifest() -> None:
    assert MODULE.id == "macros"
    assert MODULE.name == "Makra"
    assert MODULE.section is MACROS_SECTION
    assert MACROS_SECTION.id == "macros"
    assert MACROS_SECTION.model is MacrosSection
    assert MACROS_SECTION.default_enabled is True
    assert MACROS_SECTION.secrets_model is None
    assert MODULE.topics == (TopicSpec("macros", MacrosData),)
    assert MODULE.topics[0].lock == "hidden"
    assert MODULE.topics[0].volatile is False
    assert MODULE.events == (EventSpec("macro.finished", frozenset({"id", "ok"})),)
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset({Capability.AppLauncher, Capability.Terminal})
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == (BROWSER_TABS, BRANCH_INFO, JIRA_SEARCH)
    assert MODULE.commands == ()


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES


def test_manifest_widgets() -> None:
    assert [
        (w.type, w.topics({}), w.min_size, w.max_size, w.options, w.defaults)
        for w in MODULE.widgets
    ] == [
        ("macros", ("macros",), (2, 2), (6, 4), None, (DefaultPlacement("macros", 0),)),
    ]
