"""Session state machine (spec §7.1), with no DBus dependency."""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from zerknij.core.clock import Clock


class SessionStateName(StrEnum):
    ACTIVE = "active"
    LOCKED = "locked"
    SUSPENDING = "suspending"
    LOGGING_OUT = "logging_out"
    UNKNOWN = "unknown"


class SessionData(BaseModel):
    state: SessionStateName
    since: datetime


@dataclass(frozen=True)
class SessionInputs:
    session_locked: bool | None = None  # e.g. logind LockedHint; None: backend unavailable
    screensaver_active: bool | None = None  # e.g. GNOME ScreenSaver; None: backend unavailable
    sleeping: bool = False
    shutting_down: bool = False  # PrepareForShutdown(b), reversible
    logged_out: bool = False  # SIGTERM or SessionRemoved of our session, no return


def compute_state(inputs: SessionInputs) -> SessionStateName:
    if inputs.shutting_down or inputs.logged_out:
        return SessionStateName.LOGGING_OUT
    if inputs.sleeping:
        return SessionStateName.SUSPENDING
    if inputs.session_locked is None and inputs.screensaver_active is None:
        return SessionStateName.UNKNOWN
    if inputs.session_locked or inputs.screensaver_active:
        return SessionStateName.LOCKED
    return SessionStateName.ACTIVE


def after_loss(value: bool | None) -> bool | None:
    """Lock input after losing a source (error, timeout, broken bus, restart).

    A reported lock stays: only an explicit `false` from the same source can clear it.
    A missing lock becomes unknown (`None`, source skipped), which never yields `active`.
    """
    return True if value else None


@dataclass(frozen=True)
class Transition:
    previous: SessionStateName
    current: SessionStateName


class SessionTracker:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self.inputs = SessionInputs()
        self.state = compute_state(self.inputs)
        self.since = clock.now()

    def update(self, **changes: bool | None) -> Transition | None:
        """Changes the inputs (SessionInputs fields) and returns the transition if the state
        changed.
        """
        self.inputs = replace(self.inputs, **changes)  # type: ignore[arg-type]
        new_state = compute_state(self.inputs)
        if new_state == self.state:
            return None
        transition = Transition(previous=self.state, current=new_state)
        self.state = new_state
        self.since = self._clock.now()
        return transition

    def data(self) -> SessionData:
        return SessionData(state=self.state, since=self.since)
