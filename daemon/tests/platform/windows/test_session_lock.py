"""Session lock detection on Windows (`WindowsSessionLock`).

The hidden window is real, in the test's own process; `query_flags` and `lock_workstation` are
fakes, and messages are posted with `PostMessage` to the lock's own window.
"""

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest
import win32api
import win32con
import win32gui
import win32ts

from tests.helpers.wait import wait_until
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.platform.session_lock import SessionLock, SessionLockError
from zerknij.platform.windows import session_lock as session_lock_module
from zerknij.platform.windows.session_lock import THREAD_NAME, WindowsSessionLock

pytestmark = pytest.mark.windows_only

WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
WM_POWERBROADCAST = 0x0218
PBT_APMSUSPEND = 0x4
PBT_APMRESUMEAUTOMATIC = 0x12
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
ENDSESSION_LOGOFF = 0x80000000
LOCKED = 0
UNLOCKED = 1
SESSION_ID = int(win32ts.ProcessIdToSessionId(win32api.GetCurrentProcessId()))
ENDED = "Obserwacja sesji zakończyła się"

type Event = tuple[str, object]


class RecordingSink:
    """`SessionLockSink` that records calls in order and the threads they came from."""

    def __init__(self) -> None:
        self.events: list[Event] = []
        self.inputs: dict[str, bool | None] = {}
        self.detection: dict[str, bool] = {}
        self.threads: set[int] = set()

    def set_inputs(self, **changes: bool | None) -> None:
        self.threads.add(threading.get_ident())
        self.events.append(("inputs", changes))
        self.inputs.update(changes)

    def report_detection(self, backend: str, ok: bool) -> None:
        self.threads.add(threading.get_ident())
        self.events.append(("detection", (backend, ok)))
        self.detection[backend] = ok


class SlowSink(RecordingSink):
    """Takes a while to apply the end of the session, as a busy event loop would."""

    def set_inputs(self, **changes: bool | None) -> None:
        if "shutting_down" in changes:
            time.sleep(0.2)
        super().set_inputs(**changes)


def flags(value: int | None) -> Callable[[], int | None]:
    return lambda: value


def unlocked() -> int:
    return UNLOCKED


def no_lock() -> None:
    raise AssertionError("LockWorkStation called")


def make_lock(
    query_flags: Callable[[], int | None] = unlocked,
    lock_workstation: Callable[[], None] = no_lock,
) -> WindowsSessionLock:
    return WindowsSessionLock(query_flags=query_flags, lock_workstation=lock_workstation)


def session_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == THREAD_NAME]


@asynccontextmanager
async def running(
    lock: WindowsSessionLock, sink: RecordingSink
) -> AsyncIterator[asyncio.Task[None]]:
    """`lock.run(sink)` until detection works; cancelled at the end."""
    task = asyncio.create_task(lock.run(sink))
    try:
        await wait_until(lambda: sink.detection.get("wts") is True or task.done())
        assert not task.done()
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def post(lock: WindowsSessionLock, message: int, wparam: int, lparam: int = 0) -> None:
    assert lock.hwnd is not None
    win32gui.PostMessage(lock.hwnd, message, wparam, lparam)


def test_is_a_session_lock() -> None:
    lock: SessionLock = make_lock()
    assert lock is not None


async def test_initial_state_reported_before_messages() -> None:
    sink = RecordingSink()
    lock = make_lock(flags(LOCKED))
    async with running(lock, sink):
        assert sink.events == [
            ("detection", ("wts", False)),
            ("inputs", {"session_locked": None}),
            ("inputs", {"session_locked": True}),
            ("detection", ("wts", True)),
        ]
        post(lock, WM_WTSSESSION_CHANGE, WTS_SESSION_UNLOCK, SESSION_ID)
        await wait_until(lambda: sink.inputs["session_locked"] is False)
    assert sink.threads == {threading.get_ident()}


async def test_unknown_initial_state_stays_unknown() -> None:
    sink = RecordingSink()
    async with running(make_lock(flags(-1)), sink):
        assert sink.inputs == {"session_locked": None}


async def test_posted_lock_reaches_sink() -> None:
    sink = RecordingSink()
    lock = make_lock(flags(UNLOCKED))
    async with running(lock, sink):
        assert sink.inputs == {"session_locked": False}
        post(lock, WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, SESSION_ID)
        await wait_until(lambda: sink.inputs["session_locked"] is True)
    assert sink.threads == {threading.get_ident()}


async def test_posted_power_suspend_reaches_sink() -> None:
    sink = RecordingSink()
    lock = make_lock()
    async with running(lock, sink):
        post(lock, WM_POWERBROADCAST, PBT_APMSUSPEND)
        await wait_until(lambda: sink.inputs.get("sleeping") is True)
        post(lock, WM_POWERBROADCAST, PBT_APMRESUMEAUTOMATIC)
        await wait_until(lambda: sink.inputs.get("sleeping") is False)
    assert sink.threads == {threading.get_ident()}


async def test_window_registers_for_suspend_resume(monkeypatch: pytest.MonkeyPatch) -> None:
    """On Modern Standby `PBT_APMSUSPEND` and the resume messages reach only a window registered
    with `RegisterSuspendResumeNotification` (W8 checklist on the Latitude); S3 broadcasts them."""
    calls: list[tuple[str, int]] = []

    def register(hwnd: int) -> int:
        calls.append(("register", hwnd))
        return 4242

    monkeypatch.setattr(session_lock_module, "_register_suspend_resume", register)
    monkeypatch.setattr(
        session_lock_module,
        "_unregister_suspend_resume",
        lambda handle: calls.append(("unregister", handle)),
    )
    sink = RecordingSink()
    lock = make_lock()
    async with running(lock, sink):
        hwnd = lock.hwnd
        assert hwnd is not None
        assert calls == [("register", hwnd)]
    assert calls == [("register", hwnd), ("unregister", 4242)]


async def test_real_suspend_resume_registration_works() -> None:
    """The real registration succeeds for the hidden window and is undone with it."""
    sink = RecordingSink()
    lock = make_lock()
    async with running(lock, sink):
        thread = lock._thread
        assert thread is not None
        assert thread._suspend_resume is not None
    assert thread._suspend_resume is None


async def test_suspend_resume_registration_failure_is_not_fatal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the registration an S3 machine still gets the broadcast; detection keeps running."""

    def failing(hwnd: int) -> int:
        raise OSError(0, "register", None, 5)

    monkeypatch.setattr(session_lock_module, "_register_suspend_resume", failing)
    sink = RecordingSink()
    lock = make_lock()
    async with running(lock, sink):
        post(lock, WM_POWERBROADCAST, PBT_APMSUSPEND)
        await wait_until(lambda: sink.inputs.get("sleeping") is True)


async def test_power_broadcast_and_query_end_session_return_true() -> None:
    sink = RecordingSink()
    lock = make_lock()
    async with running(lock, sink):
        assert lock.hwnd is not None
        hwnd = lock.hwnd
        # SendMessage blocks until the window's thread answers; run it off the loop.
        answers = await asyncio.to_thread(
            lambda: (
                win32gui.SendMessage(hwnd, WM_QUERYENDSESSION, 0, 0),
                win32gui.SendMessage(hwnd, WM_POWERBROADCAST, PBT_APMRESUMEAUTOMATIC, 0),
            )
        )
        assert answers == (1, 1)


@pytest.mark.parametrize(
    ("message", "wparam", "lparam", "expected"),
    [
        (WM_QUERYENDSESSION, 0, ENDSESSION_LOGOFF, True),
        (WM_ENDSESSION, 0, ENDSESSION_LOGOFF, False),  # the end of the session was cancelled
    ],
)
async def test_end_session_reply_waits_until_the_sink_has_it(
    message: int, wparam: int, lparam: int, expected: bool
) -> None:
    """Windows may end the process right after the reply (LW3), so the window replies only once
    the loop has passed the change to the sink.
    """
    sink = SlowSink()
    lock = make_lock()
    async with running(lock, sink):
        hwnd = lock.hwnd
        assert hwnd is not None

        def send() -> tuple[int, bool | None]:
            answer = win32gui.SendMessage(hwnd, message, wparam, lparam)
            return answer, sink.inputs.get("shutting_down")

        answer, seen_at_reply = await asyncio.to_thread(send)
        assert seen_at_reply is expected
        if message == WM_QUERYENDSESSION:
            assert answer == 1
    assert sink.threads == {threading.get_ident()}


async def test_end_session_reply_wait_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """A loop that does not run (here blocked in SendMessage itself) delays the reply only by
    the bounded wait; the change still arrives once the loop runs.
    """
    monkeypatch.setattr(session_lock_module, "END_SESSION_REPLY_WAIT_S", 0.2)
    sink = RecordingSink()
    lock = make_lock()
    async with running(lock, sink):
        assert lock.hwnd is not None
        start = time.monotonic()
        answer = win32gui.SendMessage(lock.hwnd, WM_QUERYENDSESSION, 0, ENDSESSION_LOGOFF)
        elapsed = time.monotonic() - start
        assert answer == 1
        assert 0.15 < elapsed < 1.0
        assert "shutting_down" not in sink.inputs
        await wait_until(lambda: sink.inputs.get("shutting_down") is True)
    assert sink.threads == {threading.get_ident()}


async def test_message_during_query_wins() -> None:
    """A lock that arrives while the initial state is read is applied after it."""
    sink = RecordingSink()
    lock: WindowsSessionLock

    def query_with_lock() -> int:
        post(lock, WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, SESSION_ID)
        return UNLOCKED

    lock = make_lock(query_with_lock)
    async with running(lock, sink):
        await wait_until(lambda: sink.inputs["session_locked"] is True)
        changes = [event for event in sink.events if event[0] == "inputs"]
        assert changes == [
            ("inputs", {"session_locked": None}),
            ("inputs", {"session_locked": False}),
            ("inputs", {"session_locked": True}),
        ]


async def test_cancel_stops_thread_within_timeout() -> None:
    sink = RecordingSink()
    lock = make_lock()
    async with running(lock, sink) as task:
        hwnd = lock.hwnd
        assert hwnd is not None
        assert len(session_threads()) == 1
        start = time.monotonic()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert time.monotonic() - start < 1.0
    assert task.cancelled()
    assert session_threads() == []
    assert not win32gui.IsWindow(hwnd)
    assert lock.hwnd is None


async def test_cancel_during_query_drops_the_late_state() -> None:
    """The thread still busy with the query when cancelled: its result never reaches the sink."""
    sink = RecordingSink()
    entered = threading.Event()
    release = threading.Event()

    def slow_query() -> int:
        entered.set()
        release.wait(5)
        return LOCKED

    lock = make_lock(slow_query)
    task = asyncio.create_task(lock.run(sink))
    await wait_until(entered.is_set)
    task.cancel()
    asyncio.get_running_loop().call_later(0.05, release.set)
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    await asyncio.sleep(0.05)
    assert session_threads() == []
    assert sink.events == [("detection", ("wts", False)), ("inputs", {"session_locked": None})]


async def test_thread_death_reports_unavailable_and_keeps_lock() -> None:
    sink = RecordingSink()
    lock = make_lock(flags(UNLOCKED))
    task = asyncio.create_task(lock.run(sink))
    await wait_until(lambda: sink.detection.get("wts") is True)
    hwnd = lock.hwnd
    assert hwnd is not None
    post(lock, WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, SESSION_ID)
    await wait_until(lambda: sink.inputs["session_locked"] is True)
    win32gui.PostMessage(hwnd, win32con.WM_QUIT, 0, 0)  # the message loop ends on its own
    with pytest.raises(SourceFailure) as excinfo:
        await asyncio.wait_for(task, 2)
    assert excinfo.value.kind == ErrorKind.INTERNAL
    assert excinfo.value.message == ENDED
    assert sink.events[-2:] == [
        ("detection", ("wts", False)),
        ("inputs", {"session_locked": True}),
    ]
    assert session_threads() == []
    assert not win32gui.IsWindow(hwnd)
    assert sink.threads == {threading.get_ident()}


async def test_thread_end_is_joined_before_run_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """The thread reports its end to the loop and only then returns; `run` waits for that return,
    so no session thread outlives it (a slow return used to leave one behind on loaded runners).
    """
    original_main = session_lock_module._MessageThread._main

    def slow_return(thread: object) -> None:
        original_main(thread)  # type: ignore[arg-type]
        time.sleep(0.3)

    monkeypatch.setattr(session_lock_module._MessageThread, "_main", slow_return)
    sink = RecordingSink()
    lock = make_lock(flags(UNLOCKED))
    task = asyncio.create_task(lock.run(sink))
    await wait_until(lambda: sink.detection.get("wts") is True)
    post(lock, win32con.WM_QUIT, 0)
    with pytest.raises(SourceFailure):
        await asyncio.wait_for(task, 2)
    assert session_threads() == []


async def test_thread_death_when_unlocked_is_unknown() -> None:
    sink = RecordingSink()
    lock = make_lock(flags(UNLOCKED))
    task = asyncio.create_task(lock.run(sink))
    await wait_until(lambda: sink.detection.get("wts") is True)
    post(lock, win32con.WM_QUIT, 0)
    with pytest.raises(SourceFailure):
        await asyncio.wait_for(task, 2)
    assert sink.events[-2:] == [
        ("detection", ("wts", False)),
        ("inputs", {"session_locked": None}),
    ]


async def test_thread_error_ends_run() -> None:
    """An exception in the thread (here the initial query) is a loss, as Linux treats a broken
    bus: the reported lock stays and `run` raises.
    """
    sink = RecordingSink()
    lock = make_lock(flags(LOCKED))
    async with running(lock, sink):
        pass

    def broken_query() -> int:
        raise OSError(0, "boom", None, 1450)

    lock._query_flags = broken_query  # the same instance restarted, as by the supervisor
    restarted = RecordingSink()
    with pytest.raises(SourceFailure) as excinfo:
        await asyncio.wait_for(lock.run(restarted), 2)
    assert excinfo.value.message == ENDED
    assert isinstance(excinfo.value.__cause__, OSError)
    assert restarted.events == [
        ("detection", ("wts", False)),
        ("inputs", {"session_locked": True}),
        ("detection", ("wts", False)),
        ("inputs", {"session_locked": True}),
    ]
    assert session_threads() == []


async def test_restart_keeps_reported_lock() -> None:
    sink = RecordingSink()
    lock = make_lock(flags(LOCKED))
    async with running(lock, sink):
        pass
    lock._query_flags = flags(None)  # state unreadable after the restart
    restarted = RecordingSink()
    async with running(lock, restarted):
        assert restarted.events == [
            ("detection", ("wts", False)),
            ("inputs", {"session_locked": True}),
            ("detection", ("wts", True)),
        ]


async def test_lock_calls_lockworkstation_and_maps_failure() -> None:
    calls: list[int] = []

    def lock_workstation() -> None:
        calls.append(threading.get_ident())

    await make_lock(lock_workstation=lock_workstation).lock()
    assert len(calls) == 1
    assert calls[0] != threading.get_ident()  # a blocking call, off the loop

    def failing() -> None:
        raise OSError(0, "Access is denied.", None, 5)

    with pytest.raises(SessionLockError) as excinfo:
        await make_lock(lock_workstation=failing).lock()
    assert excinfo.value.message == "Blokada ekranu: LockWorkStation (błąd 5)"


async def test_diagnose_lines() -> None:
    name = "blokada: WTS"
    assert await make_lock(flags(UNLOCKED)).diagnose() == [
        Check(name, True, f"sesja {SESSION_ID}, stan: odblokowana")
    ]
    assert await make_lock(flags(LOCKED)).diagnose() == [
        Check(name, True, f"sesja {SESSION_ID}, stan: zablokowana")
    ]
    for value in (None, -1, 7):
        assert await make_lock(flags(value)).diagnose() == [
            Check(name, False, "stan sesji nieznany")
        ]

    def broken() -> int:
        raise OSError(0, "secret detail", None, 1450)

    assert await make_lock(broken).diagnose() == [
        Check(name, False, "nie można odczytać stanu sesji (OSError)")
    ]
