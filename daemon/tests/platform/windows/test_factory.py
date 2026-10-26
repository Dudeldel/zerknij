"""`windows_platform()` (`zerknij.platform.windows.factory`)."""

import pytest

from zerknij.platform import Capability
from zerknij.platform.windows import windows_platform
from zerknij.platform.windows.launcher import WindowsLauncher
from zerknij.platform.windows.media import WindowsMediaControl
from zerknij.platform.windows.microphone import WindowsMicrophone
from zerknij.platform.windows.service import WindowsServiceInstaller
from zerknij.platform.windows.session_lock import WindowsSessionLock
from zerknij.platform.windows.stats import WindowsSystemStats

pytestmark = pytest.mark.windows_only


def test_windows_platform_name() -> None:
    platform = windows_platform()
    assert platform.name == "windows"


def test_session_lock_defaults_to_wts() -> None:
    platform = windows_platform()
    assert isinstance(platform.session_lock, WindowsSessionLock)
    assert Capability.SessionLock in platform.available()


def test_stats_defaults_to_psutil() -> None:
    platform = windows_platform()
    assert isinstance(platform.stats, WindowsSystemStats)
    assert Capability.SystemStats in platform.available()


def test_media_defaults_to_smtc() -> None:
    platform = windows_platform()
    assert isinstance(platform.media, WindowsMediaControl)
    assert Capability.MediaControl in platform.available()


def test_microphone_defaults_to_core_audio() -> None:
    platform = windows_platform()
    assert isinstance(platform.microphone, WindowsMicrophone)
    assert Capability.Microphone in platform.available()


def test_service_defaults_to_task_scheduler() -> None:
    platform = windows_platform()
    assert isinstance(platform.service, WindowsServiceInstaller)
    assert Capability.ServiceInstaller in platform.available()


def test_launcher_defaults_to_windows_launcher() -> None:
    platform = windows_platform()
    assert isinstance(platform.launcher, WindowsLauncher)
    assert Capability.AppLauncher in platform.available()


def test_override_replaces_capability() -> None:
    fake = object()
    platform = windows_platform(media=fake)
    assert platform.media is fake
    assert Capability.MediaControl in platform.available()


def test_unknown_override_rejected() -> None:
    with pytest.raises(TypeError):
        windows_platform(teleport=object())
