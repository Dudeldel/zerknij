"""Manifest of the Claude module, asserted field by field."""

import argparse

from zerknij.core.modules import EventSpec, TopicSpec
from zerknij.modules import BUILTIN_MODULES, atlassian, browser, google, weather
from zerknij.modules.claude import CLAUDE_SECTION, MODULE, _sessions_count
from zerknij.modules.claude.config import ClaudeConfig
from zerknij.modules.claude.hooks import run_claude_hooks
from zerknij.modules.claude.sessions_logic import ClaudeSessionsData
from zerknij.modules.claude.usage import ClaudeUsageData


def test_manifest() -> None:
    assert MODULE.id == "claude"
    assert MODULE.name == "Claude"
    assert MODULE.section is CLAUDE_SECTION
    assert CLAUDE_SECTION.id == "claude"
    assert CLAUDE_SECTION.model is ClaudeConfig
    assert CLAUDE_SECTION.default_enabled is True
    assert CLAUDE_SECTION.secrets_model is None
    assert MODULE.topics == (
        TopicSpec("claude_sessions", ClaudeSessionsData, lock="counter", count=_sessions_count),
        TopicSpec("claude_usage", ClaudeUsageData),
    )
    assert MODULE.topics[1].lock == "hidden"
    assert MODULE.events == (EventSpec("claude.finished"), EventSpec("claude.needs_input"))
    assert all(event.locked_fields == frozenset() for event in MODULE.events)
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == ()
    [command] = MODULE.commands
    assert (command.name, command.parent) == ("claude-hooks", None)
    assert command.help == "dodaj lub usuń hooki Claude Code (§7.12)"
    assert command.run is run_claude_hooks


def test_command_takes_install_or_uninstall() -> None:
    [command] = MODULE.commands
    parser = argparse.ArgumentParser()
    command.configure(parser)
    [operation] = [action for action in parser._actions if action.dest == "operation"]
    assert list(operation.choices or ()) == ["install", "uninstall"]


def test_counter() -> None:
    # N from `data`, i.e. after the list is trimmed to `api.max_items`.
    assert _sessions_count({"sessions": [{}, {}, {}]}) == 3


def test_registered_after_google() -> None:
    assert BUILTIN_MODULES[:5] == (
        weather.MODULE,
        browser.MODULE,
        atlassian.MODULE,
        google.MODULE,
        MODULE,
    )
