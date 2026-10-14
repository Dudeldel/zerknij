"""`session` topic (spec §7.1): lock, sleep, logout.

The platform's `SessionLock` detects them and feeds the automaton through `SessionLockSink`; this
source publishes the state and emits `session.changed`.

Fail-closed (spec §6): a (re)start is a loss of every backend, so a reported lock stays and the
rest becomes unknown, never `active`.
"""

import structlog

from zerknij.core.clock import Clock
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.platform.session_lock import SessionLock
from zerknij.sources.session_logic import SessionStateName, SessionTracker, after_loss

log = structlog.get_logger(__name__)

LOCKISH = frozenset({SessionStateName.LOCKED, SessionStateName.SUSPENDING})
OK = "ok"
UNAVAILABLE = "unavailable"


class SessionSource(EventSource):
    """The `session` topic; the `SessionLockSink` of the platform's `SessionLock`."""

    topic = "session"

    def __init__(self, clock: Clock, lock: SessionLock) -> None:
        self._lock = lock
        self._tracker = SessionTracker(clock)
        self._ctx: SourceContext | None = None
        self._detection: dict[str, str] = {}

    def detection_status(self) -> dict[str, str]:
        return dict(self._detection)

    def mark_logging_out(self) -> None:
        self._apply(logged_out=True)

    async def lock(self) -> None:
        """Locks the screen (raises SessionLockError); the `locked` state arrives through `run`."""
        await self._lock.lock()

    def set_inputs(self, **changes: bool | None) -> None:
        self._apply(**changes)

    def report_detection(self, backend: str, ok: bool) -> None:
        self._detection[backend] = OK if ok else UNAVAILABLE

    async def run(self, ctx: SourceContext) -> None:
        self._ctx = ctx
        inputs = self._tracker.inputs
        changed = self._apply(
            session_locked=after_loss(inputs.session_locked),
            screensaver_active=after_loss(inputs.screensaver_active),
        )
        if not changed:
            ctx.publish(self._tracker.data())  # after a failure the topic is `stale`
        await self._lock.run(self)

    def _apply(self, **changes: bool | None) -> bool:
        """Changes the automaton inputs; returns whether the state changed (then it publishes and
        emits).
        """
        if self._ctx is None:
            # Before the first `run()` (a stop right after startup) it only remembers the change.
            # `run()` starts by publishing the automaton state, so a logout is not lost.
            self._tracker.update(**changes)
            return False
        was_sleeping = self._tracker.inputs.sleeping
        transition = self._tracker.update(**changes)
        resumed = was_sleeping and not self._tracker.inputs.sleeping
        if transition is not None:
            self._ctx.publish(self._tracker.data())
            self._ctx.emit("session.changed", {"state": str(transition.current)})
            log.info(
                "session_changed",
                previous=str(transition.previous),
                state=str(transition.current),
            )
        unlocked = (
            transition is not None
            and transition.current == SessionStateName.ACTIVE
            and transition.previous in LOCKISH
        )
        if resumed or unlocked:
            self._ctx.request_refresh_all()
        return transition is not None
