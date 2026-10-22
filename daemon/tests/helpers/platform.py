"""A `Platform` for tests: no DBus, only the capabilities a test passes."""

import sys
from typing import Any

import pytest

from zerknij.platform import Platform


def fake_platform(**capabilities: Any) -> Platform:
    return Platform(name="test", **capabilities)


def windows_session_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows, the default platform's lock detection reads no session state: the WTS query
    fails (instead of the guard failing the test). The counterpart of DBus addresses that point
    nowhere on Linux; nothing on Linux.
    """
    if sys.platform == "win32":
        from zerknij.platform.windows.session_lock import WindowsSessionLock

        def no_session() -> int | None:
            raise OSError(0, "no session in tests", None, 2)

        init = WindowsSessionLock.__init__
        kwdefaults = init.__kwdefaults__ or {}
        assert "query_flags" in kwdefaults
        monkeypatch.setattr(init, "__kwdefaults__", {**kwdefaults, "query_flags": no_session})
