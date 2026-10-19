"""Codex CLI session state machine (spec "Sources", decision 8), with no dependency on the DB or
the filesystem. Two inputs drive it: hooks (`apply_hook`) and thread statuses from the Codex
daemon (`apply_thread_status`, `after_daemon_lost`).

A session holds only its id, project, state and timestamps: nothing else from a hook body or a
daemon message.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel

HOOK_EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PermissionRequest",
    "PostToolUse",
    "Stop",
    "Interrupt",
    "SessionEnd",
)
# Working and waiting sessions expire after STALE_AFTER without events. `/quit` sends no end
# signal (D0), so idle and done sessions expire sooner, after IDLE_EXPIRY.
STALE_AFTER = timedelta(hours=12)
IDLE_EXPIRY = timedelta(minutes=30)
FINISHED = "codex.finished"
NEEDS_INPUT = "codex.needs_input"
# Flags of an `active` thread that mean Codex waits for the user (an approval or a question).
WAITING_FLAGS = frozenset({"waitingOnUserInput", "waitingOnApproval"})
_ACTIVE = "active"


class CodexSessionState(StrEnum):
    IDLE = "idle"
    WORKING = "working"
    WAITING_INPUT = "waiting_input"
    DONE = "done"


_SHORT_LIVED = frozenset({CodexSessionState.IDLE, CodexSessionState.DONE})


@dataclass(frozen=True)
class CodexHook:
    """The only hook body fields the daemon accepts at all."""

    event: str
    session_id: str
    cwd: str | None = None


@dataclass(frozen=True)
class CodexSession:
    id: str
    project: str
    state: CodexSessionState
    since: datetime
    last_event_at: datetime
    # Whether the Codex daemon (not a hook) set the current state; set by the D4 watcher.
    daemon_flag: bool = False


@dataclass(frozen=True)
class ThreadStatus:
    """A thread status from the Codex daemon: only its type and active flags."""

    type: str
    flags: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Outcome:
    session: CodexSession | None  # None: session removed or nonexistent
    event: str | None  # FINISHED, NEEDS_INPUT or None


class CodexSessionItem(BaseModel):
    id: str
    project: str
    state: CodexSessionState
    since: datetime


class CodexSessionsData(BaseModel):
    sessions: list[CodexSessionItem]


def _target(
    current: CodexSession | None, event: str
) -> tuple[CodexSessionState, str | None] | None:
    """Target state and event for a hook; None: the hook changes nothing."""
    State = CodexSessionState
    before = None if current is None else current.state
    match event:
        case "SessionStart" | "Interrupt":
            return State.IDLE, None
        case "UserPromptSubmit" | "PostToolUse":
            return State.WORKING, None
        case "PermissionRequest":
            return State.WAITING_INPUT, None if before == State.WAITING_INPUT else NEEDS_INPUT
        case "Stop":
            finished = before in (State.WORKING, State.WAITING_INPUT)
            return State.DONE, FINISHED if finished else None
    return None


def apply_hook(
    current: CodexSession | None,
    hook: CodexHook,
    *,
    now: datetime,
    project_of: Callable[[str], str],
) -> Outcome:
    """Applies a hook to a session (None: unknown) and returns the new session and the event to
    emit. An unknown session is created by every hook of the table except `SessionEnd`.
    """
    if hook.event == "SessionEnd":
        return Outcome(None, None)
    target = _target(current, hook.event)
    if target is None:
        return Outcome(current, None)
    state, event = target
    if hook.cwd is not None:
        project = project_of(hook.cwd)
    else:
        project = "" if current is None else current.project
    if current is None or current.state != state:
        since = now
    else:
        since = current.since
    # A hook sets the state itself, so it clears the daemon flag.
    session = CodexSession(
        hook.session_id, project, state, since, last_event_at=now, daemon_flag=False
    )
    return Outcome(session, event)


def apply_thread_status(
    current: CodexSession | None, status: ThreadStatus, *, now: datetime
) -> Outcome:
    """Applies a Codex daemon status to a session (None: a thread not known from hooks, ignored).

    An active thread waiting for the user moves the session to waiting_input with the daemon flag
    and `codex.needs_input`, unless it already waits (e.g. after `PermissionRequest`). An active
    thread without those flags returns a waiting session to working. A non-active status moves a
    waiting state the daemon set to idle (no event); otherwise it changes no state and clears the
    flag.
    """
    if current is None:
        return Outcome(None, None)
    State = CodexSessionState
    waiting = current.state == State.WAITING_INPUT
    if status.type == _ACTIVE and status.flags & WAITING_FLAGS:
        if waiting:
            return Outcome(current, None)
        session = replace(
            current, state=State.WAITING_INPUT, since=now, last_event_at=now, daemon_flag=True
        )
        return Outcome(session, NEEDS_INPUT)
    if status.type == _ACTIVE and waiting:
        session = replace(
            current, state=State.WORKING, since=now, last_event_at=now, daemon_flag=False
        )
        return Outcome(session, None)
    if status.type != _ACTIVE and waiting and current.daemon_flag:
        # The question the daemon reported ended without an active status (interrupted, killed,
        # failed) and no hook may follow: nothing else would clear the waiting state.
        session = replace(
            current, state=State.IDLE, since=now, last_event_at=now, daemon_flag=False
        )
        return Outcome(session, None)
    return Outcome(replace(current, daemon_flag=False), None)


def after_daemon_lost(session: CodexSession, *, now: datetime) -> CodexSession:
    """A session once the Codex daemon is gone: a state the daemon set (waiting_input) goes back
    to working, since nothing would clear it; any other session is returned as it is.
    """
    if not session.daemon_flag:
        return session
    return replace(session, state=CodexSessionState.WORKING, since=now, daemon_flag=False)


def is_expired(session: CodexSession, now: datetime) -> bool:
    """Whether the session has had no event for longer than its state allows."""
    limit = IDLE_EXPIRY if session.state in _SHORT_LIVED else STALE_AFTER
    return now - session.last_event_at >= limit
