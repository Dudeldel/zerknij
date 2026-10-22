"""Pure logic of session lock detection on Windows: window messages to `SessionInputs` changes.

The adapter (`session_lock.py`) receives the messages in a hidden top-level window registered with
`WTSRegisterSessionNotification`; this module maps them and imports nothing Windows-only.

Fail-closed: a console disconnect (switching to another user) counts as a lock, which only an
explicit unlock clears, and an unknown initial state stays unknown.
"""

# Message and code values from the Windows headers (winuser.h, wtsapi32.h).
WM_WTSSESSION_CHANGE = 0x02B1
WTS_CONSOLE_CONNECT = 0x1
WTS_CONSOLE_DISCONNECT = 0x2
WTS_SESSION_LOGOFF = 0x6
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
WM_POWERBROADCAST = 0x0218
PBT_APMSUSPEND = 0x4
PBT_APMRESUMESUSPEND = 0x7
PBT_APMRESUMEAUTOMATIC = 0x12
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
ENDSESSION_LOGOFF = 0x80000000
# `WTSINFOEX_LEVEL1_W.SessionFlags`.
WTS_SESSIONSTATE_LOCK = 0
WTS_SESSIONSTATE_UNLOCK = 1

# Detection backend (key of `detection_status`).
BACKEND = "wts"

_SESSION_CHANGES: dict[int, dict[str, bool]] = {
    WTS_SESSION_LOCK: {"session_locked": True},
    WTS_SESSION_UNLOCK: {"session_locked": False},
    WTS_SESSION_LOGOFF: {"logged_out": True},
    # Switching to another user may come without a lock first (LW4 fallback).
    WTS_CONSOLE_DISCONNECT: {"session_locked": True},
}
_POWER_CHANGES: dict[int, dict[str, bool]] = {
    PBT_APMSUSPEND: {"sleeping": True},
    PBT_APMRESUMESUSPEND: {"sleeping": False},
    PBT_APMRESUMEAUTOMATIC: {"sleeping": False},
}


def inputs_for_message(msg: int, wparam: int, lparam: int) -> dict[str, bool] | None:
    """The `SessionInputs` changes a window message gives, or None for any other message."""
    if msg == WM_WTSSESSION_CHANGE:
        changes = _SESSION_CHANGES.get(wparam)
    elif msg == WM_POWERBROADCAST:
        changes = _POWER_CHANGES.get(wparam)
    elif msg == WM_QUERYENDSESSION:
        # On a real sign-out only this message arrives before the process ends (LW3). The end can
        # still be cancelled, so it is the reversible `shutting_down`, not `logged_out`.
        changes = {"shutting_down": True}
    elif msg == WM_ENDSESSION:
        if not wparam:
            return {"shutting_down": False}  # the end of the session was cancelled
        changes = {"logged_out": True} if lparam & ENDSESSION_LOGOFF else {"shutting_down": True}
    else:
        return None
    return dict(changes) if changes is not None else None


def initial_inputs(flags: int | None) -> dict[str, bool | None]:
    """`session_locked` from `SessionFlags` read at start; any other value is unknown (`None`)."""
    if flags == WTS_SESSIONSTATE_LOCK:
        return {"session_locked": True}
    if flags == WTS_SESSIONSTATE_UNLOCK:
        return {"session_locked": False}
    return {"session_locked": None}
