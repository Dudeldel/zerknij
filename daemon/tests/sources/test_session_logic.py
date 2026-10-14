import itertools

import pytest

from tests.helpers.clock import FakeClock
from zerknij.sources.session_logic import (
    SessionData,
    SessionInputs,
    SessionStateName,
    SessionTracker,
    Transition,
    after_loss,
    compute_state,
)

S = SessionStateName
SOURCE_VALUES = (None, False, True)


@pytest.mark.parametrize(
    ("inputs", "expected"),
    [
        (SessionInputs(), S.UNKNOWN),
        (SessionInputs(session_locked=False, screensaver_active=False), S.ACTIVE),
        (SessionInputs(session_locked=True, screensaver_active=False), S.LOCKED),
        (SessionInputs(session_locked=False, screensaver_active=True), S.LOCKED),
        (SessionInputs(session_locked=None, screensaver_active=False), S.ACTIVE),
        (SessionInputs(session_locked=True, screensaver_active=None), S.LOCKED),
        (
            SessionInputs(session_locked=False, screensaver_active=False, sleeping=True),
            S.SUSPENDING,
        ),
        (SessionInputs(sleeping=True, shutting_down=True), S.LOGGING_OUT),
    ],
)
def test_compute_state(inputs: SessionInputs, expected: SessionStateName) -> None:
    assert compute_state(inputs) == expected


def test_tracker_follows_appendix_a_sequence() -> None:
    clock = FakeClock()
    tracker = SessionTracker(clock)
    assert tracker.data().state == S.UNKNOWN
    clock.advance(1)
    assert tracker.update(session_locked=False, screensaver_active=False) == Transition(
        S.UNKNOWN, S.ACTIVE
    )
    assert tracker.since == clock.now()
    assert tracker.update(session_locked=False) is None
    # 10:20:06.400 LockedHint → true
    clock.advance(5)
    assert tracker.update(session_locked=True) == Transition(S.ACTIVE, S.LOCKED)
    locked_since = tracker.since
    # 10:20:07.216 ActiveChanged(true): no state change
    assert tracker.update(screensaver_active=True) is None
    # 10:20:20.040 ActiveChanged(false): logind still locked
    assert tracker.update(screensaver_active=False) is None
    assert tracker.state == S.LOCKED
    assert tracker.since == locked_since
    # 10:20:20.042 LockedHint → false
    assert tracker.update(session_locked=False) == Transition(S.LOCKED, S.ACTIVE)


def test_tracker_rejects_unknown_input() -> None:
    with pytest.raises(TypeError):
        SessionTracker(FakeClock()).update(nieznane=True)


def spec_state(
    logind: bool | None, gnome: bool | None, sleeping: bool, shutting_down: bool, logged_out: bool
) -> SessionStateName:
    """The §7.1 rules written independently of compute_state."""
    if shutting_down or logged_out:
        return S.LOGGING_OUT
    if sleeping:
        return S.SUSPENDING
    available = [value for value in (logind, gnome) if value is not None]
    if not available:
        return S.UNKNOWN
    return S.LOCKED if any(available) else S.ACTIVE


@pytest.mark.parametrize(
    ("logind", "gnome", "sleeping", "shutting_down", "logged_out"),
    list(
        itertools.product(SOURCE_VALUES, SOURCE_VALUES, (False, True), (False, True), (False, True))
    ),
)
def test_compute_state_all_combinations(
    logind: bool | None, gnome: bool | None, sleeping: bool, shutting_down: bool, logged_out: bool
) -> None:
    inputs = SessionInputs(logind, gnome, sleeping, shutting_down, logged_out)
    assert compute_state(inputs) == spec_state(logind, gnome, sleeping, shutting_down, logged_out)


def test_tracker_starts_unknown_and_reports_data() -> None:
    clock = FakeClock()
    tracker = SessionTracker(clock)
    assert tracker.data() == SessionData(state=S.UNKNOWN, since=clock.now())
    clock.advance(3)
    tracker.update(session_locked=False, screensaver_active=False)
    assert tracker.data() == SessionData(state=S.ACTIVE, since=clock.now())


def test_tracker_sleep_and_resume() -> None:
    clock = FakeClock()
    tracker = SessionTracker(clock)
    tracker.update(session_locked=False, screensaver_active=False)
    assert tracker.update(sleeping=True) == Transition(S.ACTIVE, S.SUSPENDING)
    assert tracker.update(session_locked=True, screensaver_active=True) is None
    assert tracker.update(sleeping=False) == Transition(S.SUSPENDING, S.LOCKED)


def test_cancelled_shutdown_returns_to_active() -> None:
    tracker = SessionTracker(FakeClock())
    tracker.update(session_locked=False, screensaver_active=False)
    assert tracker.update(shutting_down=True) == Transition(S.ACTIVE, S.LOGGING_OUT)
    assert tracker.update(shutting_down=False) == Transition(S.LOGGING_OUT, S.ACTIVE)


def test_logout_is_final() -> None:
    tracker = SessionTracker(FakeClock())
    tracker.update(session_locked=False, screensaver_active=False)
    assert tracker.update(logged_out=True) == Transition(S.ACTIVE, S.LOGGING_OUT)
    assert tracker.update(shutting_down=True) is None
    assert tracker.update(shutting_down=False) is None
    assert tracker.update(session_locked=None, screensaver_active=None) is None  # source restart
    assert tracker.data().state == S.LOGGING_OUT


def test_losing_both_sources_means_unknown() -> None:
    tracker = SessionTracker(FakeClock())
    tracker.update(session_locked=True, screensaver_active=True)
    assert tracker.update(screensaver_active=None) is None
    assert tracker.update(session_locked=None) == Transition(S.LOCKED, S.UNKNOWN)


def test_rejected_update_keeps_state() -> None:
    tracker = SessionTracker(FakeClock())
    tracker.update(session_locked=True, screensaver_active=False)
    with pytest.raises(TypeError):
        tracker.update(session_locked=False, nieznane=True)
    assert tracker.inputs == SessionInputs(session_locked=True, screensaver_active=False)


@pytest.mark.parametrize(("value", "expected"), [(True, True), (False, None), (None, None)])
def test_after_loss_keeps_only_a_reported_lock(value: bool | None, expected: bool | None) -> None:
    assert after_loss(value) is expected
