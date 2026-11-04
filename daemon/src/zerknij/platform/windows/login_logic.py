"""Pure logic of the Windows login identity: the `WTSSessionInfoEx` reply to a login string.

`WTSQuerySessionInformationW(WTS_CURRENT_SERVER_HANDLE, WTS_CURRENT_SESSION, WTSSessionInfoEx)`
gives `WTSINFOEXW`: `Level` (DWORD) at 0, then the `WTSINFOEX_LEVEL1_W` union aligned to 8:
`SessionId` (ULONG) at 8, `SessionState` (INT) at 12, `SessionFlags` (LONG) at 16,
`WinStationName[33]` (WCHAR) at 20, `UserName[21]` at 86, `DomainName[18]` at 128, then
`LogonTime` (LARGE_INTEGER, aligned to 8) at 168. The session id and its logon time together
name one login: a session id alone is reused by the next login. The adapter (`login.py`) makes
the query; this module imports nothing Windows-only.
"""

INFO_LEVEL1 = 1
SESSION_ID_OFFSET = 8
LOGON_TIME_OFFSET = 168
_LOGON_TIME_SIZE = 8


def parse_login(raw: bytes) -> str | None:
    """`"<SessionId>-<LogonTime>"` for a level-1 reply with a non-zero logon time, else `None`
    (a reply too short, of another level, or without a logon time)."""
    if len(raw) < LOGON_TIME_OFFSET + _LOGON_TIME_SIZE:
        return None
    if int.from_bytes(raw[0:4], "little") != INFO_LEVEL1:
        return None
    session_id = int.from_bytes(raw[SESSION_ID_OFFSET : SESSION_ID_OFFSET + 4], "little")
    logon_time = int.from_bytes(
        raw[LOGON_TIME_OFFSET : LOGON_TIME_OFFSET + _LOGON_TIME_SIZE], "little", signed=True
    )
    if logon_time == 0:
        return None
    return f"{session_id}-{logon_time}"
