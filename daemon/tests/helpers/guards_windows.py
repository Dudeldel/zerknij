"""Windows test guards: home, programs, COM ports, the session lock, computer stats, media, the
microphone, the Task Scheduler, the process list and the login query (autouse).

A pytest plugin (`tests/conftest.py` lists it in `pytest_plugins` on Windows only). The Linux
counterpart is `tests/helpers/guards_linux.py`.

Fake programs on `PATH` do not work for `.exe` programs (CreateProcess searches the system
directories first), so `subprocess.Popen` itself is wrapped. asyncio's Windows subprocesses
subclass `Popen` and call `super().__init__`, so the wrapper sits on `Popen.__init__`.
"""

import ntpath
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest
import serial

from tests.helpers.fake_psutil import FakePsutil
from zerknij.platform.windows import login as windows_login
from zerknij.platform.windows.launcher import WindowsLauncher
from zerknij.platform.windows.media import WindowsMediaControl
from zerknij.platform.windows.microphone import WindowsMicrophone
from zerknij.platform.windows.serial import WindowsSerialPorts
from zerknij.platform.windows.service import WindowsServiceInstaller
from zerknij.platform.windows.session_lock import WindowsSessionLock
from zerknij.platform.windows.stats import WindowsSystemStats
from zerknij.platform.windows.terminal import WindowsTerminal
from zerknij.platform.windows.tray import TrayShell, WindowsTray

GUARD_PROGRAM = Path(__file__).with_name("guard_program.py")

# Programs a test must not really run: a guard stands in for them (exit code 97).
GUARDED_WINDOWS_PROGRAMS = ("wt", "schtasks", "powershell", "pwsh", "git", "codex")
_EXECUTABLE_SUFFIXES = (".exe", ".cmd", ".bat", ".ps1")

# Variables that point the daemon's paths somewhere other than under the home directory.
_PATH_OVERRIDES = (
    "XDG_CONFIG_HOME",
    "XDG_STATE_HOME",
    "ZERKNIJ_CONFIG_DIR",
    "ZERKNIJ_STATE_DIR",
)

_COM_PORT = re.compile(r"(\\\\\.\\)?COM\d+", re.IGNORECASE)


def program_name(program: object) -> str:
    """Basename of a program in lower case, without `.exe`, `.cmd`, `.bat` or `.ps1`."""
    name = ntpath.basename(os.fsdecode(program)).lower()
    for suffix in _EXECUTABLE_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _program_of(args: object, executable: object, shell: bool) -> str | None:
    if executable is not None:
        return program_name(executable)
    if isinstance(args, (str, bytes, os.PathLike)):
        text = os.fsdecode(args)
        if shell:
            tokens = text.split()
            return program_name(tokens[0].strip("\"'")) if tokens else None
        return program_name(text)
    items = list(args)
    return program_name(items[0]) if items else None


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test touches the real home directory or the real `%APPDATA%`.

    `Path.home()` on Windows reads `USERPROFILE` (not `HOME`), so both are set. A test that sets
    them itself (`monkeypatch.setenv`) runs after this fixture and can still do so.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    for name in _PATH_OVERRIDES:
        monkeypatch.delenv(name, raising=False)


# Guarded programs a test asked to run for real (`real_powershell`); empty otherwise.
_allowed_programs: set[str] = set()


@pytest.fixture
def real_powershell() -> Iterator[list[str]]:
    """Lets the requesting test run the real `powershell.exe`: the hook forwarder scripts are
    PowerShell (W14), and only running them shows they work. The value is the argv prefix, with
    no profile and the execution policy bypassed as in the hook command.
    """
    _allowed_programs.add("powershell")
    try:
        yield ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    finally:
        _allowed_programs.discard("powershell")


@pytest.fixture(autouse=True)
def program_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test runs a guarded program (`GUARDED_WINDOWS_PROGRAMS`) for real.

    The wrapper starts `python guard_program.py <name>` instead: `zerknij-test-guard: <name>` on
    stderr and exit code 97, the contract of the Linux guard. A test that needs such a program
    supplies its own fake through a constant or a parameter, never the real program.
    """
    original_init = subprocess.Popen.__init__

    def guarded_init(self: subprocess.Popen[Any], args: Any, *rest: Any, **kwargs: Any) -> None:
        executable = kwargs.get("executable")
        if executable is None and len(rest) > 1:
            executable = rest[1]
        name = _program_of(args, executable, bool(kwargs.get("shell")))
        if name in GUARDED_WINDOWS_PROGRAMS and name not in _allowed_programs:
            args = [sys.executable, str(GUARD_PROGRAM), name]
            if len(rest) > 1:  # (bufsize, executable, ...): drop `executable`, keep the rest
                rest = (rest[0], None, *rest[2:])
            kwargs = {k: v for k, v in kwargs.items() if k not in ("executable", "shell")}
        original_init(self, args, *rest, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "__init__", guarded_init)


@pytest.fixture(autouse=True)
def com_port_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """No test opens a real COM port.

    `serial.Serial.open` on `COM<n>` or the device form `\\\\.\\COM<n>` fails the test: right away through
    `pytest.fail` (which `except Exception` does not catch), or, if the open happened in a
    thread or a background task, at the end of the test. The fixture's value is the list of
    blocked ports; the guard test clears it.
    """
    violations: list[str] = []
    original_open = serial.Serial.open

    def guarded_open(self: serial.Serial) -> None:
        port = self.port
        if isinstance(port, str) and _COM_PORT.fullmatch(port):
            violations.append(port)
            pytest.fail(f"zerknij-test-guard: test opens a real port {port}")
        original_open(self)

    monkeypatch.setattr(serial.Serial, "open", guarded_open)
    yield violations
    if violations:
        pytest.fail(f"zerknij-test-guard: test opened real ports: {violations}")


def _no_ports() -> list[object]:
    return []


@pytest.fixture(autouse=True)
def comports_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test lists the machine's real COM ports.

    The keyword default `list_ports` of `WindowsSerialPorts` (also the one `windows_platform()`
    builds) sees no ports. A test that needs ports passes its own `list_ports`; opening one by
    the default `open_port` is stopped by `com_port_guard`.
    """
    init = WindowsSerialPorts.__init__
    kwdefaults = init.__kwdefaults__ or {}
    # A renamed parameter must fail here, not leave the real default in place.
    assert "list_ports" in kwdefaults
    monkeypatch.setattr(init, "__kwdefaults__", {**kwdefaults, "list_ports": _no_ports})


@pytest.fixture(autouse=True)
def session_lock_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """No test reads the real session state or locks the real screen.

    The keyword defaults `query_flags` and `lock_workstation` of `WindowsSessionLock` (also the one
    `windows_platform()` builds) fail the test: right away through `pytest.fail` (which
    `except Exception` does not catch), or, if the call happened in a thread, at the end of the
    test. A test passes its own fakes. The fixture's value is the list of blocked calls; the guard
    test clears it.
    """
    violations: list[str] = []

    def refuse(name: str) -> NoReturn:
        violations.append(name)
        pytest.fail(f"zerknij-test-guard: test calls the real {name}")

    def query_flags() -> int | None:
        refuse("WTSQuerySessionInformation")

    def lock_workstation() -> None:
        refuse("LockWorkStation")

    init = WindowsSessionLock.__init__
    defaults = {"query_flags": query_flags, "lock_workstation": lock_workstation}
    kwdefaults = init.__kwdefaults__ or {}
    # A renamed parameter must fail here, not leave the real default in place.
    assert defaults.keys() <= kwdefaults.keys(), defaults.keys() - kwdefaults.keys()
    monkeypatch.setattr(init, "__kwdefaults__", {**kwdefaults, **defaults})
    yield violations
    if violations:
        pytest.fail(f"zerknij-test-guard: test called the real session API: {violations}")


@pytest.fixture(autouse=True)
def sysstats_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads the real machine's statistics (computer stats).

    The keyword defaults of `WindowsSystemStats` (also the one `windows_platform()` builds):
    `psutil_module` is a fake psutil with fixed values and `read_processes` sees no processes. A
    test that needs other values passes its own `FakePsutil` or `read_processes`.
    """
    init = WindowsSystemStats.__init__
    kwdefaults = init.__kwdefaults__ or {}
    # A renamed parameter must fail here, not leave the real default in place.
    assert {"psutil_module", "read_processes"} <= kwdefaults.keys()
    monkeypatch.setattr(
        init,
        "__kwdefaults__",
        {**kwdefaults, "psutil_module": FakePsutil(), "read_processes": list},
    )


@pytest.fixture(autouse=True)
def media_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """No test reaches the real media sessions (SMTC).

    The keyword default `request_manager` of `WindowsMediaControl` (also the one
    `windows_platform()` builds) fails the test: right away through `pytest.fail` (which
    `except Exception` does not catch), or, if the call happened in a background task, at the end
    of the test. A test passes its own fake manager. The fixture's value is the list of blocked
    calls; the guard test clears it.
    """
    violations: list[str] = []

    async def request_manager() -> NoReturn:
        name = "GlobalSystemMediaTransportControlsSessionManager.request_async"
        violations.append(name)
        pytest.fail(f"zerknij-test-guard: test calls the real {name}")

    init = WindowsMediaControl.__init__
    kwdefaults = init.__kwdefaults__ or {}
    # A renamed parameter must fail here, not leave the real default in place.
    assert "request_manager" in kwdefaults
    monkeypatch.setattr(init, "__kwdefaults__", {**kwdefaults, "request_manager": request_manager})
    yield violations
    if violations:
        pytest.fail(f"zerknij-test-guard: test called the real media sessions: {violations}")


@pytest.fixture(autouse=True)
def microphone_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """No test reaches the real microphone (Core Audio): no real mute, no real notifications.

    The keyword defaults `endpoint_factory` and `notifier_factory` of `WindowsMicrophone` (also the
    one `windows_platform()` builds) fail the test: the failure reaches the awaiting call (they run
    on the microphone's COM thread), and the test fails at its end too. A test passes its own
    fakes. The fixture's value is the list of blocked calls; the guard test clears it.
    """
    violations: list[str] = []

    def refuse(name: str) -> NoReturn:
        violations.append(name)
        pytest.fail(f"zerknij-test-guard: test reaches the real {name}")

    def endpoint_factory() -> NoReturn:
        refuse("Core Audio default capture endpoint")

    def notifier_factory() -> NoReturn:
        refuse("Core Audio device notifications")

    init = WindowsMicrophone.__init__
    defaults = {"endpoint_factory": endpoint_factory, "notifier_factory": notifier_factory}
    kwdefaults = init.__kwdefaults__ or {}
    # A renamed parameter must fail here, not leave the real default in place.
    assert defaults.keys() <= kwdefaults.keys(), defaults.keys() - kwdefaults.keys()
    monkeypatch.setattr(init, "__kwdefaults__", {**kwdefaults, **defaults})
    yield violations
    if violations:
        pytest.fail(f"zerknij-test-guard: test reached the real microphone: {violations}")


@pytest.fixture(autouse=True)
def task_scheduler_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """No test reaches the real Task Scheduler (it would register or start a real task).

    The keyword default `connect` of `WindowsServiceInstaller` (also the one `windows_platform()`
    builds) fails the test: right away through `pytest.fail` (which `except Exception` does not
    catch), or, if the call happened elsewhere, at the end of the test. A test passes its own
    fake `Schedule.Service`. The fixture's value is the list of blocked calls; the guard test
    clears it.
    """
    violations: list[str] = []

    def connect() -> NoReturn:
        name = "Schedule.Service"
        violations.append(name)
        pytest.fail(f"zerknij-test-guard: test connects to the real {name}")

    init = WindowsServiceInstaller.__init__
    kwdefaults = init.__kwdefaults__ or {}
    # A renamed parameter must fail here, not leave the real default in place.
    assert "connect" in kwdefaults
    monkeypatch.setattr(init, "__kwdefaults__", {**kwdefaults, "connect": connect})
    yield violations
    if violations:
        pytest.fail(f"zerknij-test-guard: test connected to the real Task Scheduler: {violations}")


@pytest.fixture(autouse=True)
def process_list_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """No test reads the real process list or the real registry through the launcher or the
    terminal.

    The keyword defaults `processes` and `read_registry` of `WindowsLauncher` and `processes` of
    `WindowsTerminal` (also the ones `windows_platform()` builds) fail the test: right away
    through `pytest.fail` (which `except Exception` does not catch; from a thread it reaches the
    awaiting call), and at the end of the test too. A test passes its own fakes. The fixture's value is the list of blocked calls; the
    guard test clears it. `popen` needs no guard here: the `Popen` guard covers it.
    """
    violations: list[str] = []

    def refuse(name: str) -> NoReturn:
        violations.append(name)
        pytest.fail(f"zerknij-test-guard: test reaches the real {name}")

    def processes(attrs: list[str]) -> NoReturn:
        refuse("psutil.process_iter")

    def read_registry(key: str, name: str) -> NoReturn:
        refuse("registry")

    guarded: list[tuple[Any, dict[str, Any]]] = [
        (WindowsLauncher.__init__, {"processes": processes, "read_registry": read_registry}),
        (WindowsTerminal.__init__, {"processes": processes}),
    ]
    for init, defaults in guarded:
        kwdefaults = init.__kwdefaults__ or {}
        # A renamed parameter must fail here, not leave the real default in place.
        assert defaults.keys() <= kwdefaults.keys(), defaults.keys() - kwdefaults.keys()
        monkeypatch.setattr(init, "__kwdefaults__", {**kwdefaults, **defaults})
    yield violations
    if violations:
        pytest.fail(
            f"zerknij-test-guard: test reached the real process list or registry: {violations}"
        )


@pytest.fixture(autouse=True)
def tray_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """No test shows a real tray icon or menu.

    The keyword default `shell` of `WindowsTray` (also the one `windows_platform()` builds) is a
    shell whose every call fails the test: on the tray's thread `pytest.fail` ends the thread (and
    `run` raises `TrayError`), and the test fails at its end too. A test passes its own fake
    `TrayShell`. The fixture's value is the list of blocked calls; the guard test clears it.
    """
    violations: list[str] = []

    def refuse(name: str) -> NoReturn:
        violations.append(name)
        pytest.fail(f"zerknij-test-guard: WindowsTray with the real shell ({name})")

    def add(hwnd: int, icon: int, tip: str) -> bool:
        refuse("add")

    def modify(hwnd: int, icon: int, tip: str) -> bool:
        refuse("modify")

    def delete(hwnd: int) -> None:
        refuse("delete")

    def load_icon(path: Path) -> int:
        refuse("load_icon")

    def destroy_icon(handle: int) -> None:
        refuse("destroy_icon")

    def show_menu(hwnd: int, items: tuple[Any, ...]) -> int:
        refuse("show_menu")

    shell = TrayShell(
        add=add,
        modify=modify,
        delete=delete,
        load_icon=load_icon,
        destroy_icon=destroy_icon,
        show_menu=show_menu,
    )
    init = WindowsTray.__init__
    kwdefaults = init.__kwdefaults__ or {}
    # A renamed parameter must fail here, not leave the real default in place.
    assert "shell" in kwdefaults
    monkeypatch.setattr(init, "__kwdefaults__", {**kwdefaults, "shell": shell})
    yield violations
    if violations:
        pytest.fail(f"zerknij-test-guard: test used the real tray shell: {violations}")


@pytest.fixture(autouse=True)
def login_query_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """No test asks Windows for the real login (`WTSSessionInfoEx` of the current session).

    `platform.windows.login.query_session_info_ex` fails the test: right away through
    `pytest.fail` (which `except Exception` does not catch), and at the end of the test too. Code
    that needs the login takes `current_login` as a parameter, so a test passes a fake; a test of
    the adapter replaces `query_session_info_ex` itself. The fixture's value is the list of
    blocked calls; the guard test clears it.
    """
    violations: list[str] = []

    def query_session_info_ex() -> NoReturn:
        name = "WTSQuerySessionInformation(WTSSessionInfoEx)"
        violations.append(name)
        pytest.fail(f"zerknij-test-guard: test calls the real {name}")

    # A renamed function must fail here, not leave the real query in place.
    assert callable(getattr(windows_login, "query_session_info_ex", None))
    monkeypatch.setattr(windows_login, "query_session_info_ex", query_session_info_ex)
    yield violations
    if violations:
        pytest.fail(f"zerknij-test-guard: test called the real login query: {violations}")
