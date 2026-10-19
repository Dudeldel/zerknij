"""Codex session state machine: hooks (spec table) and both expiries (decision 8)."""

from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock

import pytest

from tests.helpers.clock import FakeClock
from zerknij.modules.codex.sessions_logic import (
    FINISHED,
    HOOK_EVENTS,
    IDLE_EXPIRY,
    NEEDS_INPUT,
    STALE_AFTER,
    CodexHook,
    CodexSession,
    CodexSessionState,
    apply_hook,
    is_expired,
)

S = CodexSessionState
NOW = FakeClock().now()
PRIOR_SINCE = NOW - timedelta(hours=1)
PRIOR_LAST = NOW - timedelta(minutes=10)


def project_of(cwd: str) -> str:
    return f"proj:{cwd}"


def known(state: CodexSessionState, *, daemon_flag: bool = False) -> CodexSession:
    return CodexSession(
        id="s1",
        project="proj:/w/stary",
        state=state,
        since=PRIOR_SINCE,
        last_event_at=PRIOR_LAST,
        daemon_flag=daemon_flag,
    )


def hook(event: str, cwd: str | None = "/w/repo") -> CodexHook:
    return CodexHook(event=event, session_id="s1", cwd=cwd)


def test_constants() -> None:
    assert HOOK_EVENTS == (
        "SessionStart",
        "UserPromptSubmit",
        "PermissionRequest",
        "PostToolUse",
        "Stop",
        "Interrupt",
        "SessionEnd",
    )
    assert STALE_AFTER == timedelta(hours=12)
    assert IDLE_EXPIRY == timedelta(minutes=30)
    assert FINISHED == "codex.finished"
    assert NEEDS_INPUT == "codex.needs_input"
    assert [state.value for state in S] == ["idle", "working", "waiting_input", "done"]


# Target state and event per (state before, hook). "removed": the session is gone.
EXPECTED: dict[str, dict[CodexSessionState | None, tuple[CodexSessionState | None, str | None]]] = {
    "SessionStart": {
        None: (S.IDLE, None),
        S.IDLE: (S.IDLE, None),
        S.WORKING: (S.IDLE, None),
        S.WAITING_INPUT: (S.IDLE, None),
        S.DONE: (S.IDLE, None),
    },
    "UserPromptSubmit": {
        None: (S.WORKING, None),
        S.IDLE: (S.WORKING, None),
        S.WORKING: (S.WORKING, None),
        S.WAITING_INPUT: (S.WORKING, None),
        S.DONE: (S.WORKING, None),
    },
    "PostToolUse": {
        None: (S.WORKING, None),
        S.IDLE: (S.WORKING, None),
        S.WORKING: (S.WORKING, None),
        S.WAITING_INPUT: (S.WORKING, None),
        S.DONE: (S.WORKING, None),
    },
    "PermissionRequest": {
        None: (S.WAITING_INPUT, NEEDS_INPUT),
        S.IDLE: (S.WAITING_INPUT, NEEDS_INPUT),
        S.WORKING: (S.WAITING_INPUT, NEEDS_INPUT),
        S.WAITING_INPUT: (S.WAITING_INPUT, None),
        S.DONE: (S.WAITING_INPUT, NEEDS_INPUT),
    },
    "Stop": {
        None: (S.DONE, None),
        S.IDLE: (S.DONE, None),
        S.WORKING: (S.DONE, FINISHED),
        S.WAITING_INPUT: (S.DONE, FINISHED),
        S.DONE: (S.DONE, None),
    },
    "Interrupt": {
        None: (S.IDLE, None),
        S.IDLE: (S.IDLE, None),
        S.WORKING: (S.IDLE, None),
        S.WAITING_INPUT: (S.IDLE, None),
        S.DONE: (S.IDLE, None),
    },
    "SessionEnd": {before: (None, None) for before in (None, *S)},
}
IGNORED_EVENTS = (
    "PreToolUse",
    "SubagentStart",
    "SubagentStop",
    "PreCompact",
    "PostCompact",
    "Notification",
    "Nieznane",
)
BEFORE: list[CodexSessionState | None] = [None, *S]


def test_table_covers_every_hook_event() -> None:
    assert set(EXPECTED) == set(HOOK_EVENTS)
    for event, row in EXPECTED.items():
        assert set(row) == set(BEFORE), event


@pytest.mark.parametrize("before", BEFORE, ids=lambda s: "unknown" if s is None else s.value)
@pytest.mark.parametrize("event", [*HOOK_EVENTS, *IGNORED_EVENTS])
def test_transition_table(before: CodexSessionState | None, event: str) -> None:
    current = None if before is None else known(before)
    outcome = apply_hook(current, hook(event), now=NOW, project_of=project_of)

    if event in IGNORED_EVENTS:
        # No change and no session created: also `last_event_at` stays.
        assert outcome.session == current
        assert outcome.event is None
        return
    after, emitted = EXPECTED[event][before]
    assert outcome.event == emitted
    if after is None:
        assert outcome.session is None
        return
    session = outcome.session
    assert session is not None
    assert session.id == "s1"
    assert session.state == after
    assert session.last_event_at == NOW
    assert session.project == "proj:/w/repo"
    assert session.daemon_flag is False
    # `since` changes only on creation or a state change.
    assert session.since == (NOW if current is None or current.state != after else PRIOR_SINCE)


@pytest.mark.parametrize("event", [e for e in HOOK_EVENTS if e != "SessionEnd"])
@pytest.mark.parametrize("before", list(S), ids=lambda s: s.value)
def test_every_applied_hook_clears_the_daemon_flag(event: str, before: CodexSessionState) -> None:
    outcome = apply_hook(
        known(before, daemon_flag=True), hook(event), now=NOW, project_of=project_of
    )
    assert outcome.session is not None
    assert outcome.session.daemon_flag is False


def test_ignored_event_keeps_the_daemon_flag() -> None:
    current = known(S.WAITING_INPUT, daemon_flag=True)
    outcome = apply_hook(current, hook("PreToolUse"), now=NOW, project_of=project_of)
    assert outcome.session == current


def test_hook_without_cwd_keeps_the_project() -> None:
    fake = Mock(return_value="x")
    outcome = apply_hook(known(S.WORKING), hook("Stop", cwd=None), now=NOW, project_of=fake)
    fake.assert_not_called()
    assert outcome.session is not None and outcome.session.project == "proj:/w/stary"


def test_hook_with_cwd_takes_the_project_from_it() -> None:
    fake = Mock(return_value="nowy")
    outcome = apply_hook(known(S.WORKING), hook("Stop", cwd="/w/nowy"), now=NOW, project_of=fake)
    fake.assert_called_once_with("/w/nowy")
    assert outcome.session is not None and outcome.session.project == "nowy"


def test_new_session_without_cwd_has_an_empty_project() -> None:
    fake = Mock(return_value="x")
    outcome = apply_hook(None, hook("UserPromptSubmit", cwd=None), now=NOW, project_of=fake)
    fake.assert_not_called()
    assert outcome.session is not None and outcome.session.project == ""


def test_ignored_event_does_not_call_project_of() -> None:
    fake = Mock(return_value="x")
    apply_hook(known(S.WORKING), hook("PreToolUse"), now=NOW, project_of=fake)
    apply_hook(None, hook("PreToolUse"), now=NOW, project_of=fake)
    fake.assert_not_called()


def test_session_end_of_an_unknown_session_creates_nothing() -> None:
    fake = Mock(return_value="x")
    outcome = apply_hook(None, hook("SessionEnd"), now=NOW, project_of=fake)
    assert outcome == type(outcome)(None, None)
    fake.assert_not_called()


def test_event_carries_the_session_of_the_outcome() -> None:
    outcome = apply_hook(known(S.WORKING), hook("Stop"), now=NOW, project_of=project_of)
    assert outcome.event == FINISHED
    assert outcome.session is not None
    assert (outcome.session.id, outcome.session.project) == ("s1", "proj:/w/repo")


def test_one_needs_input_for_repeated_permission_requests() -> None:
    current: CodexSession | None = None
    events = []
    for event in ("UserPromptSubmit", "PermissionRequest", "PermissionRequest", "Stop"):
        outcome = apply_hook(current, hook(event), now=NOW, project_of=project_of)
        current = outcome.session
        events.append(outcome.event)
    assert events == [None, NEEDS_INPUT, None, FINISHED]


# --- expiry (decision 8): idle and done after IDLE_EXPIRY, working and waiting after STALE_AFTER --

# (state, time since the last event, expired)
EXPIRY: list[tuple[CodexSessionState, timedelta, bool]] = [
    (S.IDLE, IDLE_EXPIRY - timedelta(seconds=1), False),
    (S.IDLE, IDLE_EXPIRY, True),
    (S.DONE, IDLE_EXPIRY - timedelta(seconds=1), False),
    (S.DONE, IDLE_EXPIRY, True),
    (S.WORKING, IDLE_EXPIRY, False),
    (S.WORKING, STALE_AFTER - timedelta(seconds=1), False),
    (S.WORKING, STALE_AFTER, True),
    (S.WAITING_INPUT, IDLE_EXPIRY, False),
    (S.WAITING_INPUT, STALE_AFTER - timedelta(seconds=1), False),
    (S.WAITING_INPUT, STALE_AFTER, True),
]


@pytest.mark.parametrize(("state", "age", "expired"), EXPIRY)
def test_expiry_table(state: CodexSessionState, age: timedelta, expired: bool) -> None:
    session = replace(known(state), last_event_at=NOW - age, since=NOW - age - timedelta(hours=1))
    assert is_expired(session, NOW) is expired


def test_expiry_counts_from_the_last_event_not_from_since() -> None:
    session = replace(known(S.DONE), since=NOW - timedelta(days=2), last_event_at=NOW)
    assert is_expired(session, NOW) is False
