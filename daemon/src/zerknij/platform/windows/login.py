"""The current Windows login: the `WTSSessionInfoEx` query of this process's session.

The reply's layout and its parsing are in `login_logic`; nothing from the session (user names)
is read beyond the session id and the logon time, and nothing is logged but the error class.
"""

import sys

assert sys.platform == "win32"

import ctypes
from ctypes import wintypes

import structlog

from zerknij.platform.windows.login_logic import parse_login

log = structlog.get_logger(__name__)

_WTS_CURRENT_SESSION = 0xFFFFFFFF
_WTS_SESSION_INFO_EX = 25


def query_session_info_ex() -> bytes:
    """The raw `WTSINFOEXW` reply for this process's session.

    `WTSQuerySessionInformationW(WTS_CURRENT_SERVER_HANDLE, WTS_CURRENT_SESSION,
    WTSSessionInfoEx)`, the buffer freed with `WTSFreeMemory`. Raises `OSError` when the query
    fails.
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
        return ctypes.string_at(buffer.value or 0, size.value)
    finally:
        wtsapi.WTSFreeMemory(buffer)


def current_login() -> str | None:
    """`"<session id>-<logon time>"` of this login; `None` when it cannot be told."""
    try:
        raw = query_session_info_ex()
    except OSError as exc:
        log.warning("login_query_failed", error=type(exc).__name__)
        return None
    return parse_login(raw)
