"""Pure logic of the Windows login identity (`login_logic`), tested on both systems.

Buffers are built with `struct` at the offsets the module documents, and the offset itself is
recomputed from `ctypes` structures laid out as in `wtsapi32.h` (WCHAR as a 2-byte integer and
LONG as a 4-byte one, so that the layout is the Windows one on Linux too).
"""

import ctypes
import struct

from zerknij.platform.windows import login_logic
from zerknij.platform.windows.login_logic import LOGON_TIME_OFFSET, parse_login

REPLY_SIZE = 232  # sizeof(WTSINFOEXW)
LOGON_TIME = 134_067_000_000_000_000  # a FILETIME in 2025


def reply(*, level: int = 1, session_id: int = 2, logon_time: int = LOGON_TIME) -> bytes:
    raw = bytearray(REPLY_SIZE)
    struct.pack_into("<I", raw, 0, level)
    struct.pack_into("<I", raw, 8, session_id)
    struct.pack_into("<i", raw, 12, 0)  # SessionState: WTSActive
    struct.pack_into("<i", raw, 16, 1)  # SessionFlags: unlocked
    struct.pack_into("<q", raw, LOGON_TIME_OFFSET, logon_time)
    struct.pack_into("<q", raw, LOGON_TIME_OFFSET + 8, logon_time + 1)  # LastInputTime
    return bytes(raw)


def test_parse_login_level1() -> None:
    assert parse_login(reply()) == f"2-{LOGON_TIME}"
    assert parse_login(reply(session_id=7, logon_time=5)) == "7-5"


def test_parse_login_other_level() -> None:
    assert parse_login(reply(level=2)) is None
    assert parse_login(reply(level=0)) is None


def test_parse_login_short_buffer() -> None:
    assert parse_login(b"") is None
    assert parse_login(reply()[: LOGON_TIME_OFFSET + 7]) is None
    assert parse_login(reply()[: LOGON_TIME_OFFSET + 8]) == f"2-{LOGON_TIME}"


def test_parse_login_zero_time() -> None:
    assert parse_login(reply(logon_time=0)) is None


WCHAR = ctypes.c_uint16


class _LargeIntegerParts(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class LARGE_INTEGER(ctypes.Union):
    _fields_ = [("u", _LargeIntegerParts), ("QuadPart", ctypes.c_int64)]


class WTSINFOEX_LEVEL1_W(ctypes.Structure):
    _fields_ = [
        ("SessionId", ctypes.c_uint32),
        ("SessionState", ctypes.c_int32),
        ("SessionFlags", ctypes.c_int32),
        ("WinStationName", WCHAR * 33),
        ("UserName", WCHAR * 21),
        ("DomainName", WCHAR * 18),
        ("LogonTime", LARGE_INTEGER),
        ("LastInputTime", LARGE_INTEGER),
        ("DisconnectTime", LARGE_INTEGER),
        ("ConnectTime", LARGE_INTEGER),
        ("CurrentTime", LARGE_INTEGER),
        ("IncomingBytes", ctypes.c_uint32),
        ("OutgoingBytes", ctypes.c_uint32),
        ("IncomingFrames", ctypes.c_uint32),
        ("OutgoingFrames", ctypes.c_uint32),
        ("IncomingCompressedBytes", ctypes.c_uint32),
        ("OutgoingCompressedBytes", ctypes.c_uint32),
    ]


class WTSINFOEX_LEVEL_W(ctypes.Union):
    _fields_ = [("WTSInfoExLevel1", WTSINFOEX_LEVEL1_W)]


class WTSINFOEXW(ctypes.Structure):
    _fields_ = [("Level", ctypes.c_uint32), ("Data", WTSINFOEX_LEVEL_W)]


def test_offset_matches_the_layout() -> None:
    data = WTSINFOEXW.Data.offset
    assert data == login_logic.SESSION_ID_OFFSET
    assert data + WTSINFOEX_LEVEL1_W.SessionId.offset == login_logic.SESSION_ID_OFFSET
    assert data + WTSINFOEX_LEVEL1_W.SessionFlags.offset == 16
    assert data + WTSINFOEX_LEVEL1_W.WinStationName.offset == 20
    assert data + WTSINFOEX_LEVEL1_W.UserName.offset == 86
    assert data + WTSINFOEX_LEVEL1_W.DomainName.offset == 128
    assert data + WTSINFOEX_LEVEL1_W.LogonTime.offset == LOGON_TIME_OFFSET == 168
    assert ctypes.sizeof(WTSINFOEXW) == REPLY_SIZE
