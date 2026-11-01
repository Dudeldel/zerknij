"""Manifest of the Codex module, asserted field by field."""

import dataclasses
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from zerknij.core.modules import EventSpec, ModuleContext, TopicSpec
from zerknij.core.setup import ActionStep, CheckStep, FormStep, InfoStep, SaveStep, WaitStep
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.codex import CODEX_SECTION, MODULE, _sessions_count
from zerknij.modules.codex.config import CodexConfig
from zerknij.modules.codex.hooks import CODEX_HOOKS_COMMAND
from zerknij.modules.codex.sessions import CodexSessionsSource
from zerknij.modules.codex.sessions_logic import CodexSessionsData
from zerknij.modules.codex.setup import check, install_hooks, trusted
from zerknij.modules.codex.usage import CodexUsageData
from zerknij.modules.codex.watcher import daemon_socket


def test_manifest() -> None:
    assert MODULE in BUILTIN_MODULES
    assert MODULE.id == "codex"
    assert MODULE.name == "Codex"
    assert MODULE.section is CODEX_SECTION
    assert CODEX_SECTION.id == "codex"
    assert CODEX_SECTION.model is CodexConfig
    assert CODEX_SECTION.default_enabled is False
    assert CODEX_SECTION.secrets_model is None
    assert MODULE.topics == (
        TopicSpec("codex_sessions", CodexSessionsData, lock="counter", count=_sessions_count),
        TopicSpec("codex_usage", CodexUsageData),
    )
    assert MODULE.topics[1].lock == "hidden"
    # No fields while locked: the project name is content.
    assert MODULE.events == (EventSpec("codex.finished"), EventSpec("codex.needs_input"))
    assert all(event.locked_fields == frozenset() for event in MODULE.events)
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == ()
    assert MODULE.commands == (CODEX_HOOKS_COMMAND,)
    assert MODULE.setup is not None
    # Off by default, so the wizard ends with a save; it starts with the command, which the check
    # runs (the service's PATH may lack nvm's node).
    assert MODULE.setup.steps == (
        FormStep("command", fields=("codex_command",)),
        CheckStep("check", check),
        ActionStep("hooks", install_hooks),
        InfoStep("trust"),
        WaitStep("trusted", trusted, interval_s=3.0),
        SaveStep("save"),
    )


def test_registered_right_after_claude() -> None:
    ids = [module.id for module in BUILTIN_MODULES]
    assert ids.index("codex") == ids.index("claude") + 1


def test_sessions_count_is_the_length_of_the_published_list() -> None:
    assert _sessions_count({"sessions": []}) == 0
    assert _sessions_count({"sessions": [{"id": "a"}, {"id": "b"}]}) == 2


@pytest.mark.parametrize("unix_sockets", [True, False])
def test_watcher_only_with_unix_socket_clients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unix_sockets: bool
) -> None:
    """The sessions source watches the Codex daemon's socket only where the system has Unix socket
    clients; on Windows the sessions come from hooks only (W15, LX2)."""
    monkeypatch.setattr("zerknij.modules.codex.unix_socket_clients", lambda: unix_sockets)
    fields: dict[str, Any] = {f.name: None for f in dataclasses.fields(ModuleContext)}
    connection = sqlite3.connect(":memory:")
    fields.update(
        config=CodexConfig(codex_home=tmp_path),
        max_items=5,
        services={},
        db=SimpleNamespace(connection=connection),
    )
    try:
        parts = MODULE.build(ModuleContext(**fields))
        [sessions] = [s for s in parts.sources if isinstance(s, CodexSessionsSource)]
        expected = daemon_socket(tmp_path) if unix_sockets else None
        assert sessions._daemon_socket == expected
    finally:
        connection.close()
