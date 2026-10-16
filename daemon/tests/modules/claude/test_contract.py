"""Contract between the Claude module's parts: `claude-hooks install`, the hooks endpoint, session
machine."""

from zerknij.modules.claude import hooks, routes, sessions_logic


def test_installed_events_are_the_events_of_the_session_automaton() -> None:
    assert set(hooks.HOOK_EVENTS) == sessions_logic.HOOK_EVENTS


def test_hook_script_posts_to_the_daemon_endpoint() -> None:
    assert hooks.HOOK_URL_PATH == routes.HOOK_PATH
