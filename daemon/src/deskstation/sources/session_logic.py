"""Automat stanu sesji (spec §7.1), bez zależności od DBus."""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from deskstation.core.clock import Clock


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
    logind_locked: bool | None = None  # None: źródło niedostępne
    gnome_active: bool | None = None  # None: źródło niedostępne
    sleeping: bool = False
    shutting_down: bool = False  # PrepareForShutdown(b), odwracalne
    logged_out: bool = False  # SIGTERM albo SessionRemoved naszej sesji, bez powrotu


def compute_state(inputs: SessionInputs) -> SessionStateName:
    if inputs.shutting_down or inputs.logged_out:
        return SessionStateName.LOGGING_OUT
    if inputs.sleeping:
        return SessionStateName.SUSPENDING
    if inputs.logind_locked is None and inputs.gnome_active is None:
        return SessionStateName.UNKNOWN
    if inputs.logind_locked or inputs.gnome_active:
        return SessionStateName.LOCKED
    return SessionStateName.ACTIVE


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
        """Zmienia wejścia (pola SessionInputs) i zwraca przejście, jeśli zmienił się stan."""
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
