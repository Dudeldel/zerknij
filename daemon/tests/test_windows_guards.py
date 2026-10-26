"""Guards from `tests/helpers/guards_windows.py`: tests touch neither real programs, ports, the
real session nor the real home directory."""

import asyncio
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
import serial

from tests.helpers.guards_windows import GUARDED_WINDOWS_PROGRAMS, program_name
from zerknij.platform.windows import windows_platform
from zerknij.platform.windows.launcher import WindowsLauncher
from zerknij.platform.windows.media import WindowsMediaControl
from zerknij.platform.windows.microphone import WindowsMicrophone
from zerknij.platform.windows.service import WindowsServiceInstaller
from zerknij.platform.windows.session_lock import WindowsSessionLock
from zerknij.platform.windows.terminal import WindowsTerminal

pytestmark = pytest.mark.windows_only


async def test_git_from_asyncio_is_guarded() -> None:
    process = await asyncio.create_subprocess_exec(
        "git", "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await process.communicate()
    assert process.returncode == 97
    assert b"zerknij-test-guard: git" in stderr
    assert stdout == b""


def test_powershell_from_subprocess_run_is_guarded() -> None:
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "exit 0"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 97
    assert "zerknij-test-guard: powershell" in result.stderr


@pytest.mark.parametrize("name", GUARDED_WINDOWS_PROGRAMS)
def test_every_guarded_program_is_guarded(name: str) -> None:
    result = subprocess.run([name, "--version"], capture_output=True, text=True, check=False)
    assert result.returncode == 97
    assert f"zerknij-test-guard: {name}" in result.stderr


@pytest.mark.parametrize(
    "program",
    [
        r"C:\Windows\System32\WindowsPowerShell\v1.0\POWERSHELL.EXE",
        "Git.CMD",
        "schtasks.exe",
        Path("wt.exe"),
    ],
)
def test_path_case_and_suffix_do_not_bypass_the_guard(program: str | Path) -> None:
    result = subprocess.run([program, "-?"], capture_output=True, text=True, check=False)
    assert result.returncode == 97
    assert "zerknij-test-guard" in result.stderr


def test_executable_argument_does_not_bypass_the_guard() -> None:
    result = subprocess.run(
        ["anything"], executable="git.exe", capture_output=True, text=True, check=False
    )
    assert result.returncode == 97
    assert "zerknij-test-guard: git" in result.stderr


def test_other_programs_run_for_real() -> None:
    result = subprocess.run(
        [sys.executable, "-c", "print('real')"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "real"


@pytest.mark.parametrize(
    ("program", "expected"),
    [
        ("git", "git"),
        ("GIT.EXE", "git"),
        (r"C:\Program Files\PowerShell\7\pwsh.exe", "pwsh"),
        ("/usr/bin/wt.cmd", "wt"),
        ("script.ps1", "script"),
        ("python", "python"),
    ],
)
def test_program_name_is_basename_without_suffix(program: str, expected: str) -> None:
    assert program_name(program) == expected


@pytest.mark.parametrize("port", ["COM3", "com12", r"\\.\COM4"])
def test_com_port_open_fails_the_test(port: str, com_port_guard: list[str]) -> None:
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        serial.Serial(port)
    assert com_port_guard == [port]
    com_port_guard.clear()  # the guard error is expected here


def test_com_port_guard_failure_survives_broad_except(com_port_guard: list[str]) -> None:
    """The daemon code catches `Exception`; the guard error still reaches the test."""
    caught = False
    try:
        try:
            serial.Serial("COM3")
        except Exception:
            caught = True
    except pytest.fail.Exception:
        pass
    assert not caught
    assert com_port_guard == ["COM3"]  # the guard would report an error at test end
    com_port_guard.clear()


def test_other_port_names_pass_the_guard(com_port_guard: list[str]) -> None:
    with pytest.raises(serial.SerialException):
        serial.Serial("NOT-A-PORT")
    assert com_port_guard == []


def test_home_and_appdata_are_in_tmp_path(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert Path.home() == home
    assert home.is_dir()
    assert os.environ["HOME"] == str(home)
    assert os.environ["USERPROFILE"] == str(home)
    assert os.environ["APPDATA"] == str(home / "AppData" / "Roaming")
    assert os.environ["LOCALAPPDATA"] == str(home / "AppData" / "Local")
    assert os.environ["CLAUDE_CONFIG_DIR"] == str(tmp_path / "claude")
    assert os.environ["CODEX_HOME"] == str(tmp_path / "codex")
    for name in ("ZERKNIJ_CONFIG_DIR", "ZERKNIJ_STATE_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        assert name not in os.environ


async def test_default_lock_workstation_fails_the_test(session_lock_guard: list[str]) -> None:
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await WindowsSessionLock().lock()
    assert session_lock_guard == ["LockWorkStation"]
    session_lock_guard.clear()  # the guard error is expected here


async def test_default_session_query_fails_the_test(session_lock_guard: list[str]) -> None:
    lock = windows_platform().session_lock
    assert isinstance(lock, WindowsSessionLock)
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await lock.diagnose()
    assert session_lock_guard == ["WTSQuerySessionInformation"]
    session_lock_guard.clear()  # the guard error is expected here


async def test_default_media_manager_fails_the_test(media_guard: list[str]) -> None:
    media = windows_platform().media
    assert isinstance(media, WindowsMediaControl)
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await media.player_running("Spotify")
    assert media_guard == ["GlobalSystemMediaTransportControlsSessionManager.request_async"]
    media_guard.clear()  # the guard error is expected here


async def test_default_microphone_endpoint_fails_the_test(microphone_guard: list[str]) -> None:
    microphone = windows_platform().microphone
    assert isinstance(microphone, WindowsMicrophone)
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await microphone.set_muted(True)
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        async with microphone.changes():
            pass
    assert microphone_guard == ["Core Audio default capture endpoint"] * 2
    microphone_guard.clear()  # the guard error is expected here


class _QuietEndpoint:
    """Just enough of a capture endpoint to reach the notifier."""

    def watch(self, on_volume: Callable[[], None]) -> None:
        pass

    def unwatch(self) -> None:
        pass


async def test_default_microphone_notifier_fails_the_test(microphone_guard: list[str]) -> None:
    microphone = WindowsMicrophone(endpoint_factory=_QuietEndpoint)
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        async with microphone.changes():
            pass
    assert microphone_guard == ["Core Audio device notifications"]
    microphone_guard.clear()  # the guard error is expected here


async def test_default_task_scheduler_connection_fails_the_test(
    task_scheduler_guard: list[str], tmp_path: Path
) -> None:
    service = windows_platform().service
    assert isinstance(service, WindowsServiceInstaller)
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await service.diagnose()
    executable = tmp_path / "pythonw.exe"
    executable.write_bytes(b"")
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        service.install(executable)
    assert task_scheduler_guard == ["Schedule.Service", "Schedule.Service"]
    task_scheduler_guard.clear()  # the guard error is expected here


async def test_default_process_list_fails_the_test(process_list_guard: list[str]) -> None:
    launcher = windows_platform().launcher
    assert isinstance(launcher, WindowsLauncher)
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await launcher.is_running("Spotify")
    assert process_list_guard == ["psutil.process_iter"]
    process_list_guard.clear()  # the guard error is expected here


async def test_default_terminal_process_list_fails_the_test(
    process_list_guard: list[str],
) -> None:
    terminal = windows_platform().terminal
    assert isinstance(terminal, WindowsTerminal)
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await asyncio.to_thread(terminal.running_markers, "m/0/")
    assert process_list_guard == ["psutil.process_iter"]
    process_list_guard.clear()  # the guard error is expected here


def test_default_registry_reader_fails_the_test(process_list_guard: list[str]) -> None:
    launcher = windows_platform().launcher
    assert isinstance(launcher, WindowsLauncher)
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        launcher.browser_command()
    assert process_list_guard == ["registry"]
    process_list_guard.clear()  # the guard error is expected here
