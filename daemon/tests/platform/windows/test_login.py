"""The current Windows login (`platform.windows.login`) with a fake WTS query."""

import struct

import pytest
from structlog.testing import capture_logs

from zerknij.platform import login as neutral_login
from zerknij.platform.windows import login as login_module
from zerknij.platform.windows.login_logic import LOGON_TIME_OFFSET

pytestmark = pytest.mark.windows_only


def reply(session_id: int, logon_time: int) -> bytes:
    raw = bytearray(232)
    struct.pack_into("<I", raw, 0, 1)
    struct.pack_into("<I", raw, 8, session_id)
    struct.pack_into("<q", raw, LOGON_TIME_OFFSET, logon_time)
    return bytes(raw)


def test_current_login_parses_the_query(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(login_module, "query_session_info_ex", lambda: reply(3, 1234))
    assert login_module.current_login() == "3-1234"
    assert neutral_login.current_login() == "3-1234"  # the neutral dispatch reaches it


def test_query_error_gives_none(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing() -> bytes:
        raise OSError(5, "Access is denied")

    monkeypatch.setattr(login_module, "query_session_info_ex", failing)
    with capture_logs() as logs:
        assert login_module.current_login() is None
    assert logs == [{"event": "login_query_failed", "error": "OSError", "log_level": "warning"}]


def test_guard_blocks_real_query(login_query_guard: list[str]) -> None:
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        login_module.current_login()
    assert login_query_guard == ["WTSQuerySessionInformation(WTSSessionInfoEx)"]
    login_query_guard.clear()  # the guard error is expected here
