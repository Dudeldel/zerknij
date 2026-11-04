"""Guard from `conftest.py`: tests without their own fakes do not touch desktop programs or bus."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.helpers.doctor_lines import lines
from tests.helpers.fake_tray import InertTray
from zerknij.platform.launcher import LaunchError, ProcessCheckError
from zerknij.platform.linux import linux_platform
from zerknij.platform.microphone import MicrophoneError

pytestmark = pytest.mark.linux_only

GUARDED = ("systemd-run", "systemctl", "gnome-terminal", "pactl", "pgrep", "codex")


def test_guard_programs_come_first_on_path(tmp_path: Path) -> None:
    guard_dir = tmp_path / "guard-bin"
    assert os.environ["PATH"].split(os.pathsep)[0] == str(guard_dir)
    assert shutil.which("pactl") == str(guard_dir / "pactl")


@pytest.mark.parametrize("program", GUARDED)
def test_guard_program_fails_with_97_and_message(program: str) -> None:
    result = subprocess.run([program, "-x", "x"], capture_output=True, text=True, check=False)
    assert result.returncode == 97
    assert "zerknij-test-guard" in result.stderr
    assert result.stdout == ""


async def test_platform_microphone_runs_the_guard() -> None:
    microphone = linux_platform().microphone
    assert microphone is not None
    with pytest.raises(MicrophoneError) as excinfo:
        await microphone.is_muted()
    assert excinfo.value.message == "pactl: kod wyjścia 97"


async def test_platform_launcher_runs_the_guard() -> None:
    launcher = linux_platform().launcher
    assert launcher is not None
    with pytest.raises(LaunchError) as launch_info:
        await launcher.launch(["google-chrome"])
    assert str(launch_info.value) == (
        "Program google-chrome zakończył się kodem 97 zaraz po uruchomieniu"
    )
    with pytest.raises(ProcessCheckError) as check_info:
        await launcher.is_running("Discord")
    assert check_info.value.message == "pgrep: kod wyjścia 97"


async def test_platform_service_runs_the_guard() -> None:
    service = linux_platform().service
    assert service is not None
    assert lines(await service.diagnose()) == [
        "✘ usługa systemd: zerknij.service: unknown (instalacja: zerknij install-service)"
    ]


def test_pgrep_guard_exit_code() -> None:
    assert subprocess.run(["pgrep", "-x", "x"], check=False).returncode == 97


def test_session_bus_points_to_a_missing_socket() -> None:
    address = os.environ["DBUS_SESSION_BUS_ADDRESS"]
    assert address == "unix:path=/nonexistent/zerknij-test-session-bus"
    assert not Path(address.removeprefix("unix:path=")).exists()


async def test_platform_tray_is_inert() -> None:
    tray = linux_platform(session_bus_address="unix:path=/nonexistent/x").tray
    assert isinstance(tray, InertTray)
    assert tray.bus_address == "unix:path=/nonexistent/x"
    assert await tray.host_problem() is None
