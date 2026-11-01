"""Session lock on Windows: WTS session notifications in a hidden top-level window.

A message thread owns a hidden top-level window (a message-only window gets no broadcasts such as
`WM_POWERBROADCAST`) registered with `WTSRegisterSessionNotification` and, for sleep on Modern
Standby, `RegisterSuspendResumeNotification` (S3 broadcasts the power messages to every top-level
window, Modern Standby sends them only to registered ones). Lock, unlock, sign-out,
console disconnect, sleep and the end of the session reach the window as messages, which
`session_logic` maps to `SessionInputs` changes; the thread hands them to the event loop, and only
the loop thread calls the sink. For the end of the session (`WM_QUERYENDSESSION`, `WM_ENDSESSION`)
the window replies only after the loop has applied the change, at most
`END_SESSION_REPLY_WAIT_S` later: on a sign-out Windows may end the process right after the reply.

Fail-closed (spec §6), as on Linux:
- every (re)start is a loss: detection unavailable, a reported lock stays, the rest is unknown;
- the initial state (`WTSSessionInfoEx`) is applied before the queued messages, so a change that
  arrives during the query wins; an unreadable state stays unknown;
- the thread ending or failing is a loss too, and `run` raises (the supervisor restarts it).

Nothing from the session (user names, window titles) is read or logged.
"""

import sys

assert sys.platform == "win32"

import asyncio
import ctypes
import itertools
import threading
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

import pywintypes
import structlog
import win32api
import win32con
import win32gui
import win32ts

from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.i18n import Message, Param
from zerknij.core.topics import ErrorKind
from zerknij.platform.session_lock import SessionLockError, SessionLockSink
from zerknij.platform.windows.session_logic import (
    BACKEND,
    WM_ENDSESSION,
    WM_POWERBROADCAST,
    WM_QUERYENDSESSION,
    WM_WTSSESSION_CHANGE,
    initial_inputs,
    inputs_for_message,
)
from zerknij.sources.session_logic import after_loss

log = structlog.get_logger(__name__)

LOCK_PREFIX = "Blokada ekranu"
ENDED = "Obserwacja sesji zakończyła się"
THREAD_NAME = "zerknij-session-lock"
STOP_TIMEOUT_S = 1.0
# The end of the session: the window procedure replies only after the loop has applied the change
# (or after this long), because Windows may end the process right after the reply (LW3).
END_SESSION_REPLY_WAIT_S = 1.0
_END_SESSION = frozenset({WM_QUERYENDSESSION, WM_ENDSESSION})
_CLASS_PREFIX = "ZerknijSessionLock"
# Every window gets its own class, so a thread that did not stop in time does not block a restart.
_class_ids = itertools.count()

# `WTSQuerySessionInformationW(WTS_CURRENT_SERVER_HANDLE, WTS_CURRENT_SESSION, WTSSessionInfoEx)`
# gives `WTSINFOEXW`: `Level` (DWORD) at 0, then the `WTSINFOEX_LEVEL1_W` union aligned to 8:
# `SessionId` at 8, `SessionState` at 12, `SessionFlags` (LONG) at 16.
_WTS_CURRENT_SESSION = 0xFFFFFFFF
_WTS_SESSION_INFO_EX = 25
_INFO_LEVEL1 = 1
_FLAGS_OFFSET = 16


def _wts_session_flags() -> int | None:
    """`SessionFlags` of this process's session, or None when the reply is not level 1.

    Raises `OSError` when the query fails.
    """
    wtsapi = ctypes.WinDLL("wtsapi32", use_last_error=True)
    query = wtsapi.WTSQuerySessionInformationW
    query.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD),
    ]
    query.restype = wintypes.BOOL
    buffer = ctypes.c_void_p()
    size = wintypes.DWORD()
    if not query(
        None, _WTS_CURRENT_SESSION, _WTS_SESSION_INFO_EX, ctypes.byref(buffer), ctypes.byref(size)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        raw = ctypes.string_at(buffer.value or 0, size.value)
    finally:
        wtsapi.WTSFreeMemory(buffer)
    if len(raw) < _FLAGS_OFFSET + 4 or int.from_bytes(raw[0:4], "little") != _INFO_LEVEL1:
        return None
    return int.from_bytes(raw[_FLAGS_OFFSET : _FLAGS_OFFSET + 4], "little", signed=True)


def _lock_workstation() -> None:
    """`LockWorkStation()`; raises `OSError` when it fails."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if not user32.LockWorkStation():
        raise ctypes.WinError(ctypes.get_last_error())


_DEVICE_NOTIFY_WINDOW_HANDLE = 0


def _register_suspend_resume(hwnd: int) -> int:
    """`RegisterSuspendResumeNotification` for `hwnd`; the registration handle.

    On Modern Standby (S0 low power idle) `PBT_APMSUSPEND` and the resume messages reach only
    windows registered this way (W8 checklist on the Latitude); S3 broadcasts them to every
    top-level window. Raises `OSError` when it fails.
    """
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    register = user32.RegisterSuspendResumeNotification
    register.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    register.restype = wintypes.HANDLE
    handle = register(hwnd, _DEVICE_NOTIFY_WINDOW_HANDLE)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return int(handle)


def _unregister_suspend_resume(handle: int) -> None:
    """`UnregisterSuspendResumeNotification`; raises `OSError` when it fails."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    unregister = user32.UnregisterSuspendResumeNotification
    unregister.argtypes = [wintypes.HANDLE]
    unregister.restype = wintypes.BOOL
    if not unregister(handle):
        raise ctypes.WinError(ctypes.get_last_error())


# The stub leaves `ProcessIdToSessionId` untyped.
_process_session_id: Callable[[int], int] = win32ts.ProcessIdToSessionId


def _session_id() -> int:
    return int(_process_session_id(win32api.GetCurrentProcessId()))


class _MessageThread:
    """One run's hidden window and its message loop, on a thread of its own.

    The thread passes every change to the event loop (`call_soon_threadsafe`); there it reaches
    the sink only while the run is active, so nothing arrives after `run` has ended.
    """

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        query_flags: Callable[[], int | None],
        on_changes: Callable[[dict[str, bool | None]], None],
        on_ready: Callable[[], None],
    ) -> None:
        self._loop = loop
        self._query_flags = query_flags
        self._on_changes = on_changes
        self._on_ready = on_ready
        self._mutex = threading.Lock()
        self._hwnd: int | None = None
        self._stopping = False
        self._registered = False  # message thread only
        self._suspend_resume: int | None = None  # message thread only
        self._active = True  # loop thread only
        self.done: asyncio.Future[BaseException | None] = loop.create_future()
        self._thread = threading.Thread(target=self._main, name=THREAD_NAME, daemon=True)

    @property
    def hwnd(self) -> int | None:
        with self._mutex:
            return self._hwnd

    def start(self) -> None:
        self._thread.start()

    def deactivate(self) -> None:
        """From now on nothing from this thread reaches the sink (loop thread)."""
        self._active = False

    async def stop(self, timeout_s: float) -> None:
        """Closes the window (`WM_CLOSE`) and waits for the thread to end within `timeout_s`."""
        with self._mutex:
            self._stopping = True
            hwnd = self._hwnd
        if hwnd is not None:
            try:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except pywintypes.error:
                pass  # the window is already being destroyed; the thread is ending
        done, _ = await asyncio.wait({self.done}, timeout=timeout_s)
        if not done:
            log.warning("session_thread_stop_timeout", timeout_s=timeout_s)
            return
        self.join(timeout_s)

    def join(self, timeout_s: float) -> None:
        """Waits for the thread to return after it reported its end (`done`).

        Returning is the only step left after the report, so this does not block in practice.
        """
        self._thread.join(timeout_s)

    def _main(self) -> None:
        error: BaseException | None = None
        try:
            self._serve()
        except BaseException as exc:  # handed to `run`, which raises
            error = exc
        try:
            self._loop.call_soon_threadsafe(self._finish, error)
        except RuntimeError:
            pass  # the event loop is closed: nobody waits any more

    def _serve(self) -> None:
        hinstance = win32api.GetModuleHandle(None)
        # The stub marks the fields read-only; pywin32 sets them.
        window_class: Any = win32gui.WNDCLASS()
        window_class.lpszClassName = f"{_CLASS_PREFIX}{next(_class_ids)}"
        window_class.lpfnWndProc = self._window_proc
        window_class.hInstance = hinstance
        atom = win32gui.RegisterClass(window_class)
        try:
            hwnd = int(
                win32gui.CreateWindowEx(
                    0,
                    window_class.lpszClassName,
                    "",
                    win32con.WS_OVERLAPPED,  # top-level and never shown
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    hinstance,
                    None,
                )
            )
            try:
                self._watch(hwnd)
            finally:
                with self._mutex:
                    self._hwnd = None
                if win32gui.IsWindow(hwnd):
                    win32gui.DestroyWindow(hwnd)
        finally:
            win32gui.UnregisterClass(atom, hinstance)

    def _watch(self, hwnd: int) -> None:
        win32ts.WTSRegisterSessionNotification(hwnd, win32ts.NOTIFY_FOR_THIS_SESSION)
        self._registered = True
        try:
            self._suspend_resume = _register_suspend_resume(hwnd)
        except OSError as exc:
            # S3 still broadcasts the power messages; Modern Standby then goes unnoticed.
            log.warning("session_suspend_resume_register_failed", winerror=exc.winerror)
        with self._mutex:
            self._hwnd = hwnd
            stopping = self._stopping
        if stopping:  # cancelled before the window existed
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        # Messages that arrive during the query wait in the queue, so they are applied after it.
        changes = initial_inputs(self._query_flags())
        if changes["session_locked"] is not None:  # unknown: the state after the loss stays
            self._post(self._on_changes, changes)
        self._post(self._on_ready)
        win32gui.PumpMessages()

    def _window_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == win32con.WM_DESTROY:
            self._unregister(hwnd)
            win32gui.PostQuitMessage(0)
            return 0
        changes = inputs_for_message(msg, wparam, lparam)
        if changes is not None:
            if msg in _END_SESSION:
                applied = threading.Event()
                if self._post(self._on_changes, changes, applied=applied):
                    applied.wait(END_SESSION_REPLY_WAIT_S)  # on timeout the reply goes anyway
            else:
                self._post(self._on_changes, changes)
        if msg in (WM_POWERBROADCAST, WM_QUERYENDSESSION):
            return 1  # TRUE: sleep and the end of the session may go on
        if msg in (WM_WTSSESSION_CHANGE, WM_ENDSESSION):
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def _unregister(self, hwnd: int) -> None:
        if self._suspend_resume is not None:
            handle, self._suspend_resume = self._suspend_resume, None
            try:
                _unregister_suspend_resume(handle)
            except OSError as exc:
                log.warning("session_suspend_resume_unregister_failed", winerror=exc.winerror)
        if not self._registered:
            return
        self._registered = False
        try:
            win32ts.WTSUnRegisterSessionNotification(hwnd)
        except pywintypes.error as exc:
            log.warning("session_unregister_failed", winerror=exc.winerror)

    def _post(
        self,
        callback: Callable[..., None],
        *args: Any,
        applied: threading.Event | None = None,
    ) -> bool:
        """Hands `callback(*args)` to the event loop; whether it was handed over.

        `applied` is set on the loop thread once the callback has run (or was dropped).
        """
        try:
            self._loop.call_soon_threadsafe(self._deliver, callback, args, applied)
        except RuntimeError:
            return False  # the event loop is closed: the daemon is stopping
        return True

    def _deliver(
        self,
        callback: Callable[..., None],
        args: tuple[Any, ...],
        applied: threading.Event | None,
    ) -> None:
        try:
            if self._active:
                callback(*args)
        finally:
            if applied is not None:
                applied.set()

    def _finish(self, error: BaseException | None) -> None:
        if not self.done.done():
            self.done.set_result(error)


class WindowsSessionLock:
    """`SessionLock` through WTS session notifications and `LockWorkStation`."""

    def __init__(
        self,
        *,
        query_flags: Callable[[], int | None] = _wts_session_flags,
        lock_workstation: Callable[[], None] = _lock_workstation,
        stop_timeout_s: float = STOP_TIMEOUT_S,
    ) -> None:
        self._query_flags = query_flags
        self._lock_workstation = lock_workstation
        self._stop_timeout_s = stop_timeout_s
        self._sink: SessionLockSink | None = None
        self._thread: _MessageThread | None = None
        # `session_locked` as last passed to the sink: a loss keeps the lock it reported.
        self._reported: bool | None = None

    @property
    def hwnd(self) -> int | None:
        """The hidden window while the message thread runs."""
        return self._thread.hwnd if self._thread is not None else None

    async def lock(self) -> None:
        """Locks the screen; the `locked` state then arrives as `WTS_SESSION_LOCK`."""
        try:
            await asyncio.to_thread(self._lock_workstation)
        except OSError as exc:
            code = exc.winerror if exc.winerror else exc.errno
            raise SessionLockError(f"{LOCK_PREFIX}: LockWorkStation (błąd {code})") from exc
        log.info("session_lock_requested")

    async def diagnose(self) -> list[Check]:
        try:
            flags, session_id = await asyncio.to_thread(self._read_state)
        except Exception as exc:
            error = {"error": type(exc).__name__}
            return [Check("check_name.lock_wts", False, "check.wts_unreadable", error)]
        locked = initial_inputs(flags)["session_locked"]
        if locked is None:
            return [Check("check_name.lock_wts", False, "check.wts_unknown")]
        state = Message("check.wts_locked") if locked else Message("check.wts_unlocked")
        params: dict[str, Param] = {"session": session_id, "state": state}
        return [Check("check_name.lock_wts", True, "check.wts_session", params)]

    def _read_state(self) -> tuple[int | None, int]:
        return self._query_flags(), _session_id()

    async def run(self, sink: SessionLockSink) -> None:
        self._sink = sink
        sink.report_detection(BACKEND, False)
        # A restart is a loss of the backend.
        self._set({"session_locked": after_loss(self._reported)})
        thread = _MessageThread(
            asyncio.get_running_loop(), self._query_flags, self._set, self._ready
        )
        self._thread = thread
        thread.start()
        try:
            error = await asyncio.shield(thread.done)
        finally:
            thread.deactivate()
            if not thread.done.done():  # cancelled
                await thread.stop(self._stop_timeout_s)
        # The thread ended on its own: a loss, and a restart through the supervisor. No thread of
        # this run outlives it.
        thread.join(self._stop_timeout_s)
        sink.report_detection(BACKEND, False)
        self._set({"session_locked": after_loss(self._reported)})
        log.warning(
            "session_detection_failed",
            source=BACKEND,
            error=type(error).__name__ if error is not None else "ended",
        )
        raise SourceFailure(ErrorKind.INTERNAL, ENDED) from error

    def _ready(self) -> None:
        assert self._sink is not None  # set by `run()` before the thread starts
        self._sink.report_detection(BACKEND, True)
        log.info("session_detection_ok", source=BACKEND)

    def _set(self, changes: dict[str, bool | None]) -> None:
        assert self._sink is not None  # set by `run()` before the thread starts
        if "session_locked" in changes:
            self._reported = changes["session_locked"]
        self._sink.set_inputs(**changes)
