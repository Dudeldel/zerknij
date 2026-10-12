"""Contract between Claude modules: `claude-hooks install`, the hooks endpoint, session machine."""

from zerknij import claude_hooks
from zerknij.api import hooks
from zerknij.sources import claude_sessions_logic


def test_installed_events_are_the_events_of_the_session_automaton() -> None:
    assert set(claude_hooks.HOOK_EVENTS) == claude_sessions_logic.HOOK_EVENTS


def test_hook_script_posts_to_the_daemon_endpoint() -> None:
    assert claude_hooks.HOOK_URL_PATH == hooks.HOOK_PATH
