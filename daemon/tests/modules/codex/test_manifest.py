"""Manifest of the Codex module, asserted field by field."""

from zerknij.core.modules import TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.codex import CODEX_SECTION, MODULE
from zerknij.modules.codex.config import CodexConfig
from zerknij.modules.codex.usage import CodexUsageData


def test_manifest() -> None:
    assert MODULE in BUILTIN_MODULES
    assert MODULE.id == "codex"
    assert MODULE.name == "Codex"
    assert MODULE.section is CODEX_SECTION
    assert CODEX_SECTION.id == "codex"
    assert CODEX_SECTION.model is CodexConfig
    assert CODEX_SECTION.default_enabled is False
    assert CODEX_SECTION.secrets_model is None
    assert MODULE.topics == (TopicSpec("codex_usage", CodexUsageData),)
    assert MODULE.topics[0].lock == "hidden"
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()
    assert MODULE.setup is None


def test_registered_right_after_claude() -> None:
    ids = [module.id for module in BUILTIN_MODULES]
    assert ids.index("codex") == ids.index("claude") + 1
