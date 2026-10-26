"""A `Platform` for tests: no DBus, only the capabilities a test passes."""

import sys
from typing import Any

import pytest

from zerknij.platform import Platform


def fake_platform(**capabilities: Any) -> Platform:
    return Platform(name="test", **capabilities)


def windows_session_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows, the default platform reads no session state: the WTS query of lock detection
    the media session manager (SMTC) and the connection to the Task Scheduler fail (instead of the
    guards failing the test). The counterpart of DBus addresses that point nowhere on Linux
    (logind and MPRIS); nothing on Linux.
    """
    if sys.platform == "win32":
        import pywintypes

        from zerknij.platform.windows.media import WindowsMediaControl
        from zerknij.platform.windows.service import WindowsServiceInstaller
        from zerknij.platform.windows.session_lock import WindowsSessionLock

        def no_session() -> int | None:
            raise OSError(0, "no session in tests", None, 2)

        async def no_media_manager() -> Any:
            raise OSError(0, "no media sessions in tests", None, 2)

        def no_scheduler() -> Any:
            raise pywintypes.com_error(-2147221005, "no Task Scheduler in tests", None, None)

        for init, name, fake in (
            (WindowsSessionLock.__init__, "query_flags", no_session),
            (WindowsMediaControl.__init__, "request_manager", no_media_manager),
            (WindowsServiceInstaller.__init__, "connect", no_scheduler),
        ):
            kwdefaults = init.__kwdefaults__ or {}
            assert name in kwdefaults
            monkeypatch.setattr(init, "__kwdefaults__", {**kwdefaults, name: fake})
