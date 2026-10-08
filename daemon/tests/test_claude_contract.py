"""Kontrakt między modułami Claude: `claude-hooks install`, endpoint hooków i automat sesji."""

from deskstation import claude_hooks
from deskstation.api import hooks
from deskstation.sources import claude_sessions_logic


def test_installed_events_are_the_events_of_the_session_automaton() -> None:
    assert set(claude_hooks.HOOK_EVENTS) == claude_sessions_logic.HOOK_EVENTS


def test_hook_script_posts_to_the_daemon_endpoint() -> None:
    assert claude_hooks.HOOK_URL_PATH == hooks.HOOK_PATH
