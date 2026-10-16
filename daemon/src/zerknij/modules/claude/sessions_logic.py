"""Claude Code session state machine (spec §7.12), with no dependency on the DB or filesystem."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel

HOOK_EVENTS = frozenset(
    {"SessionStart", "UserPromptSubmit", "Notification", "PostToolUse", "Stop", "SessionEnd"}
)
STALE_AFTER = timedelta(hours=12)
FINISHED = "claude.finished"
NEEDS_INPUT = "claude.needs_input"
# Notification types (`notification_type`) at which Claude waits for a human. The others
# (`idle_prompt` after ~60 s, `auth_success` and new ones) do not change the state.
NEEDS_INPUT_TYPES = frozenset({"permission_prompt", "elicitation_dialog"})


class ClaudeSessionState(StrEnum):
    IDLE = "idle"
    WORKING = "working"
    WAITING_INPUT = "waiting_input"
    DONE = "done"


@dataclass(frozen=True)
class ClaudeHook:
    """The only hook body fields the daemon accepts at all (spec §12)."""

    event: str
    session_id: str
    cwd: str | None = None
    source: str | None = None
    notification_type: str | None = None


@dataclass(frozen=True)
class ClaudeSession:
    id: str
    cwd: str
    project: str
    state: ClaudeSessionState
    since: datetime
    last_event_at: datetime


@dataclass(frozen=True)
class HookOutcome:
    session: ClaudeSession | None  # None: session removed or nonexistent
    event: str | None  # FINISHED, NEEDS_INPUT or None


class ClaudeSessionItem(BaseModel):
    id: str
    project: str
    cwd: str
    state: ClaudeSessionState
    since: datetime


class ClaudeSessionsData(BaseModel):
    sessions: list[ClaudeSessionItem]


def _target(
    current: ClaudeSession | None, hook: ClaudeHook
) -> tuple[ClaudeSessionState, str | None] | None:
    """Target state and event for a hook; None: the hook creates nothing (unknown session)."""
    State = ClaudeSessionState
    match hook.event:
        case "SessionStart":
            # Compaction during a response must not lose a later `claude.finished`.
            if current is not None and hook.source == "compact":
                return current.state, None
            return State.IDLE, None
        case "UserPromptSubmit":
            return State.WORKING, None
        case "Notification":
            if hook.notification_type in NEEDS_INPUT_TYPES:
                return State.WAITING_INPUT, NEEDS_INPUT
            return None if current is None else (current.state, None)
        case "PostToolUse":
            if current is None or current.state == State.WAITING_INPUT:
                return State.WORKING, None
            return current.state, None
        case "Stop":
            finished = current is not None and current.state in (State.WORKING, State.WAITING_INPUT)
            return State.DONE, FINISHED if finished else None
    return None


def apply_hook(
    current: ClaudeSession | None,
    hook: ClaudeHook,
    *,
    now: datetime,
    project_of: Callable[[str], str],
) -> HookOutcome:
    """Applies a hook to a session (None: unknown) and returns the new session and the event to
    emit.
    """
    if hook.event not in HOOK_EVENTS:
        return HookOutcome(current, None)
    if hook.event == "SessionEnd":
        return HookOutcome(None, None)
    target = _target(current, hook)
    if target is None:
        return HookOutcome(current, None)
    state, event = target

    if current is None:
        cwd = hook.cwd or ""
        project = project_of(cwd) if hook.cwd is not None else ""
        session = ClaudeSession(hook.session_id, cwd, project, state, since=now, last_event_at=now)
    else:
        cwd, project = current.cwd, current.project
        if hook.cwd is not None and hook.cwd != current.cwd:
            cwd, project = hook.cwd, project_of(hook.cwd)
        since = now if state != current.state else current.since
        session = ClaudeSession(current.id, cwd, project, state, since, last_event_at=now)
    return HookOutcome(session, event)
