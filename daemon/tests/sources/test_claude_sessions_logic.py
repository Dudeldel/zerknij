from datetime import timedelta
from typing import Any
from unittest.mock import Mock

import pytest

from deskstation.sources.claude_sessions_logic import (
    FINISHED,
    HOOK_EVENTS,
    NEEDS_INPUT,
    NEEDS_INPUT_TYPES,
    STALE_AFTER,
    ClaudeHook,
    ClaudeSession,
    ClaudeSessionState,
    apply_hook,
)
from tests.helpers.clock import FakeClock

S = ClaudeSessionState
NOW = FakeClock().now()
PRIOR_SINCE = NOW - timedelta(hours=1)
PRIOR_LAST = NOW - timedelta(minutes=30)


def project_of(cwd: str) -> str:
    return f"proj:{cwd}"


def known(state: ClaudeSessionState, *, cwd: str = "/w/repo") -> ClaudeSession:
    return ClaudeSession(
        id="s1",
        cwd=cwd,
        project=project_of(cwd),
        state=state,
        since=PRIOR_SINCE,
        last_event_at=PRIOR_LAST,
    )


def hook(event: str, **extra: Any) -> ClaudeHook:
    return ClaudeHook(event=event, session_id="s1", **extra)


def test_constants() -> None:
    assert HOOK_EVENTS == {
        "SessionStart",
        "UserPromptSubmit",
        "Notification",
        "PostToolUse",
        "Stop",
        "SessionEnd",
    }
    assert NEEDS_INPUT_TYPES == {"permission_prompt", "elicitation_dialog"}
    assert STALE_AFTER == timedelta(hours=12)
    assert FINISHED == "claude.finished"
    assert NEEDS_INPUT == "claude.needs_input"


# (stan przed (None: brak sesji), zdarzenie, dodatkowe pola hooka, stan po (None: brak), zdarzenie)
TRANSITIONS: list[tuple[ClaudeSessionState | None, str, dict[str, Any], Any, str | None]] = [
    (None, "SessionStart", {}, S.IDLE, None),
    (S.WORKING, "SessionStart", {"source": "startup"}, S.IDLE, None),
    (S.DONE, "SessionStart", {"source": "resume"}, S.IDLE, None),
    (S.WORKING, "SessionStart", {"source": "compact"}, S.WORKING, None),
    (S.WAITING_INPUT, "SessionStart", {"source": "compact"}, S.WAITING_INPUT, None),
    (None, "SessionStart", {"source": "compact"}, S.IDLE, None),
    (S.IDLE, "UserPromptSubmit", {}, S.WORKING, None),
    (S.DONE, "UserPromptSubmit", {}, S.WORKING, None),
    (S.WORKING, "UserPromptSubmit", {}, S.WORKING, None),
    (None, "UserPromptSubmit", {}, S.WORKING, None),
    (
        S.WORKING,
        "Notification",
        {"notification_type": "permission_prompt"},
        S.WAITING_INPUT,
        NEEDS_INPUT,
    ),
    (
        S.WORKING,
        "Notification",
        {"notification_type": "elicitation_dialog"},
        S.WAITING_INPUT,
        NEEDS_INPUT,
    ),
    (
        S.WAITING_INPUT,
        "Notification",
        {"notification_type": "permission_prompt"},
        S.WAITING_INPUT,
        NEEDS_INPUT,
    ),
    (S.DONE, "Notification", {"notification_type": "idle_prompt"}, S.DONE, None),
    (S.WORKING, "Notification", {"notification_type": "idle_prompt"}, S.WORKING, None),
    (S.WORKING, "Notification", {"notification_type": "auth_success"}, S.WORKING, None),
    (S.WORKING, "Notification", {}, S.WORKING, None),
    (S.WORKING, "Notification", {"notification_type": "nowy_typ"}, S.WORKING, None),
    (
        None,
        "Notification",
        {"notification_type": "permission_prompt"},
        S.WAITING_INPUT,
        NEEDS_INPUT,
    ),
    (None, "Notification", {"notification_type": "idle_prompt"}, None, None),
    (None, "Notification", {}, None, None),
    (S.WAITING_INPUT, "PostToolUse", {}, S.WORKING, None),
    (S.IDLE, "PostToolUse", {}, S.IDLE, None),
    (S.WORKING, "PostToolUse", {}, S.WORKING, None),
    (S.DONE, "PostToolUse", {}, S.DONE, None),
    (None, "PostToolUse", {}, S.WORKING, None),
    (S.WORKING, "Stop", {}, S.DONE, FINISHED),
    (S.WAITING_INPUT, "Stop", {}, S.DONE, FINISHED),
    (S.IDLE, "Stop", {}, S.DONE, None),
    (S.DONE, "Stop", {}, S.DONE, None),
    (None, "Stop", {}, S.DONE, None),
    (S.WORKING, "SessionEnd", {}, None, None),
    (None, "SessionEnd", {}, None, None),
]


@pytest.mark.parametrize(("before", "event", "extra", "after", "emitted"), TRANSITIONS)
def test_transition_table(
    before: ClaudeSessionState | None,
    event: str,
    extra: dict[str, Any],
    after: ClaudeSessionState | None,
    emitted: str | None,
) -> None:
    current = None if before is None else known(before)
    outcome = apply_hook(
        current, hook(event, cwd="/w/repo", **extra), now=NOW, project_of=project_of
    )
    assert outcome.event == emitted
    if after is None:
        assert outcome.session is None
        return
    session = outcome.session
    assert session is not None
    assert session.id == "s1"
    assert session.state == after
    assert session.last_event_at == NOW
    # `since` zmienia się tylko przy utworzeniu albo zmianie stanu.
    assert session.since == (NOW if current is None or current.state != after else PRIOR_SINCE)
    if emitted is not None:
        assert session.project == "proj:/w/repo"


def test_unknown_event_changes_nothing() -> None:
    current = known(S.WORKING)
    outcome = apply_hook(current, hook("PreToolUse", cwd="/inny"), now=NOW, project_of=project_of)
    assert outcome.session == current
    assert outcome.session is not None and outcome.session.last_event_at == PRIOR_LAST
    assert outcome.event is None


def test_unknown_event_for_unknown_session_creates_nothing() -> None:
    outcome = apply_hook(None, hook("PreToolUse"), now=NOW, project_of=project_of)
    assert outcome.session is None
    assert outcome.event is None


def test_event_data_source_is_session_and_project() -> None:
    outcome = apply_hook(
        known(S.WORKING), hook("Stop", cwd="/w/repo"), now=NOW, project_of=project_of
    )
    assert outcome.session is not None
    assert (outcome.session.id, outcome.session.project) == ("s1", "proj:/w/repo")


def test_compaction_in_the_middle_of_an_answer_keeps_the_finished_event() -> None:
    """Review Focus 4: UserPromptSubmit, SessionStart(compact), Stop daje jedno claude.finished."""
    current: ClaudeSession | None = None
    events: list[str | None] = []
    for item in (
        hook("UserPromptSubmit", cwd="/w/repo"),
        hook("SessionStart", cwd="/w/repo", source="compact"),
        hook("Stop", cwd="/w/repo"),
    ):
        outcome = apply_hook(current, item, now=NOW, project_of=project_of)
        current = outcome.session
        events.append(outcome.event)
    assert events.count(FINISHED) == 1
    assert current is not None and current.state == S.DONE


def test_cwd_change_updates_project_and_calls_project_of_once() -> None:
    fake = Mock(return_value="nowy")
    outcome = apply_hook(
        known(S.WORKING, cwd="/w/stary"),
        hook("PostToolUse", cwd="/w/nowy"),
        now=NOW,
        project_of=fake,
    )
    assert outcome.session is not None
    assert (outcome.session.cwd, outcome.session.project) == ("/w/nowy", "nowy")
    fake.assert_called_once_with("/w/nowy")


def test_same_cwd_does_not_call_project_of() -> None:
    fake = Mock(return_value="x")
    apply_hook(known(S.WORKING), hook("PostToolUse", cwd="/w/repo"), now=NOW, project_of=fake)
    fake.assert_not_called()


def test_missing_cwd_keeps_the_current_one() -> None:
    fake = Mock(return_value="x")
    outcome = apply_hook(known(S.WORKING), hook("PostToolUse"), now=NOW, project_of=fake)
    fake.assert_not_called()
    assert outcome.session is not None and outcome.session.cwd == "/w/repo"


def test_new_session_without_cwd_has_empty_path_and_project() -> None:
    fake = Mock(return_value="x")
    outcome = apply_hook(None, hook("UserPromptSubmit"), now=NOW, project_of=fake)
    fake.assert_not_called()
    assert outcome.session is not None
    assert outcome.session.cwd == "" and outcome.session.project == ""


def test_new_session_with_cwd_calls_project_of_once() -> None:
    fake = Mock(return_value="repo")
    outcome = apply_hook(None, hook("UserPromptSubmit", cwd="/w/repo"), now=NOW, project_of=fake)
    fake.assert_called_once_with("/w/repo")
    assert outcome.session is not None and outcome.session.project == "repo"
