"""`windows_platform()` (`zerknij.platform.windows.factory`)."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from tests.helpers.config import make_config
from zerknij.core.loader import resolve
from zerknij.i18n import load_texts
from zerknij.modules import BUILTIN_MODULES
from zerknij.platform import Capability
from zerknij.platform.terminal import TerminalTabSpec
from zerknij.platform.windows import windows_platform
from zerknij.platform.windows.launcher import WindowsLauncher
from zerknij.platform.windows.media import WindowsMediaControl
from zerknij.platform.windows.microphone import WindowsMicrophone
from zerknij.platform.windows.serial import WindowsSerialPorts
from zerknij.platform.windows.service import WindowsServiceInstaller
from zerknij.platform.windows.session_lock import WindowsSessionLock
from zerknij.platform.windows.stats import WindowsSystemStats
from zerknij.platform.windows.terminal import WindowsTerminal
from zerknij.platform.windows.terminal_logic import wt_argv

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


def test_serial_defaults_to_com_ports() -> None:
    platform = windows_platform()
    assert isinstance(platform.serial, WindowsSerialPorts)
    assert Capability.SerialPorts in platform.available()


def test_terminal_defaults_to_windows_terminal() -> None:
    platform = windows_platform()
    assert isinstance(platform.terminal, WindowsTerminal)
    assert Capability.Terminal in platform.available()


class RecordingLauncher:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        self.calls.append(list(argv))


async def test_terminal_launches_through_the_launcher_in_use() -> None:
    launcher = RecordingLauncher()
    terminal = windows_platform(launcher=launcher).terminal
    assert isinstance(terminal, WindowsTerminal)
    tabs = [(TerminalTabSpec(cwd=Path(r"C:\work\app")), "m/0/0")]
    await terminal.open_tabs(tabs)
    assert launcher.calls == [wt_argv(tabs)]


def test_no_launcher_no_terminal() -> None:
    platform = windows_platform(launcher=None)
    assert platform.terminal is None
    assert Capability.Terminal not in platform.available()


def test_override_replaces_capability() -> None:
    fake = object()
    platform = windows_platform(media=fake)
    assert platform.media is fake
    assert Capability.MediaControl in platform.available()


def test_unknown_override_rejected() -> None:
    with pytest.raises(TypeError):
        windows_platform(teleport=object())


def test_no_notification_monitor_so_discord_is_disabled() -> None:
    """W17, variant A: an unpackaged process may poll the notification centre but not subscribe
    to its changes (LD1); the user deferred a polling monitor, so a `discord` section leaves the
    module disabled with the loader's reason."""
    platform = windows_platform()
    assert platform.notifications is None
    assert Capability.NotificationMonitor not in platform.available()
    resolution = resolve(BUILTIN_MODULES, make_config(discord={"command": ["discord"]}), platform)
    [discord] = [entry for entry in resolution.disabled if entry.module.id == "discord"]
    assert (load_texts("pl").render(discord.reason), discord.ok) == (
        "Wymaga NotificationMonitor, niedostępne na tej platformie",
        False,
    )
