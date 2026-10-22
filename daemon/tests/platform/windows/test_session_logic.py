"""Pure logic of Windows session lock detection (`session_logic`), tested on both systems.

Messages are given by their numeric values from the Windows headers, so the constants are pinned
too.
"""

from zerknij.platform.windows import session_logic
from zerknij.platform.windows.session_logic import initial_inputs, inputs_for_message

WM_WTSSESSION_CHANGE = 0x02B1
WM_POWERBROADCAST = 0x0218
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
ENDSESSION_LOGOFF = 0x80000000
SESSION_ID = 3


def test_lock_unlock() -> None:
    assert inputs_for_message(WM_WTSSESSION_CHANGE, 0x7, SESSION_ID) == {"session_locked": True}
    assert inputs_for_message(WM_WTSSESSION_CHANGE, 0x8, SESSION_ID) == {"session_locked": False}


def test_logoff_is_logged_out() -> None:
    assert inputs_for_message(WM_WTSSESSION_CHANGE, 0x6, SESSION_ID) == {"logged_out": True}


def test_suspend_and_resume() -> None:
    assert inputs_for_message(WM_POWERBROADCAST, 0x4, 0) == {"sleeping": True}
    assert inputs_for_message(WM_POWERBROADCAST, 0x7, 0) == {"sleeping": False}
    assert inputs_for_message(WM_POWERBROADCAST, 0x12, 0) == {"sleeping": False}


def test_unrelated_messages_ignored() -> None:
    # Other session changes: remote connect and disconnect, logon, remote control, create,
    # terminate.
    for code in (0x3, 0x4, 0x5, 0x9, 0xA, 0xB):
        assert inputs_for_message(WM_WTSSESSION_CHANGE, code, SESSION_ID) is None
    # Power status and power setting changes.
    assert inputs_for_message(WM_POWERBROADCAST, 0xA, 0) is None
    assert inputs_for_message(WM_POWERBROADCAST, 0x8013, 0) is None
    # WM_CLOSE, WM_DESTROY, WM_TIMER.
    for msg in (0x0010, 0x0002, 0x0113):
        assert inputs_for_message(msg, 0x7, 0) is None


def test_initial_flags_lock_unlock_unknown() -> None:
    assert initial_inputs(0) == {"session_locked": True}
    assert initial_inputs(1) == {"session_locked": False}
    assert initial_inputs(-1) == {"session_locked": None}  # WTS_SESSIONSTATE_UNKNOWN
    assert initial_inputs(2) == {"session_locked": None}
    assert initial_inputs(None) == {"session_locked": None}


def test_end_session_with_logoff_is_logged_out() -> None:
    """LW3 fallback: WM_ENDSESSION when the user signs out."""
    assert inputs_for_message(WM_ENDSESSION, 1, ENDSESSION_LOGOFF) == {"logged_out": True}
    # LPARAM as a sign-extended 32-bit value.
    assert inputs_for_message(WM_ENDSESSION, 1, -0x80000000) == {"logged_out": True}


def test_end_session_without_logoff_is_shutting_down() -> None:
    """LW3 fallback: WM_ENDSESSION at a shutdown or restart."""
    assert inputs_for_message(WM_ENDSESSION, 1, 0) == {"shutting_down": True}
    assert inputs_for_message(WM_ENDSESSION, 1, 0x1) == {"shutting_down": True}  # CLOSEAPP


def test_query_end_session_is_shutting_down() -> None:
    """LW3: on a real sign-out only WM_QUERYENDSESSION arrives before the process ends. It can
    still be cancelled, so it is the reversible `shutting_down`, whatever the lParam.
    """
    for lparam in (ENDSESSION_LOGOFF, -0x80000000, 0, 0x1):
        assert inputs_for_message(WM_QUERYENDSESSION, 0, lparam) == {"shutting_down": True}


def test_cancelled_end_session_clears_shutting_down() -> None:
    """LW3: WM_ENDSESSION with wParam FALSE, the end of the session was cancelled."""
    assert inputs_for_message(WM_ENDSESSION, 0, ENDSESSION_LOGOFF) == {"shutting_down": False}
    assert inputs_for_message(WM_ENDSESSION, 0, 0) == {"shutting_down": False}


def test_console_disconnect_is_locked() -> None:
    """LW4 fallback: switching user disconnects the console; only an unlock clears it."""
    assert inputs_for_message(WM_WTSSESSION_CHANGE, 0x2, SESSION_ID) == {"session_locked": True}
    assert inputs_for_message(WM_WTSSESSION_CHANGE, 0x1, SESSION_ID) is None


def test_backend_name() -> None:
    assert session_logic.BACKEND == "wts"
