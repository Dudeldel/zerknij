"""App launcher on Windows (`WindowsLauncher`): `Popen`, psutil and the registry.

A program starts detached (`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`, streams on `DEVNULL`) so
it outlives the daemon: live check LL2 showed that a child of the task's process survives both
`schtasks /End` and a crash of the process, because the task's job object silently lets
descendants break away. `launch` polls for an early exit instead of waiting on a thread (it would
hold up the daemon's shutdown until the application ends) and never kills the process.

Entry points are injected (`popen`, `processes`, `read_registry`), so tests pass fakes. Error
messages only from constants, the program name, exit codes and the exception's class name.
"""

import sys

assert sys.platform == "win32"

import asyncio
import ntpath
import os
import shutil
import subprocess
import winreg
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import psutil

from zerknij.platform.launcher import LaunchError, ProcessCheckError
from zerknij.platform.windows import launcher_logic

# How long `launch` waits for an early exit (a program that keeps running is a success).
LAUNCH_CHECK_S = 0.5
_POLL_S = 0.05
_CREATION_FLAGS = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP

_MACHINE_ENVIRONMENT = r"HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
_USER_ENVIRONMENT = r"HKCU\Environment"
_APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
_HIVES = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}


def _read_registry(key: str, name: str) -> str | None:
    """A string value of `HIVE\\subkey` (`name` empty: the default value); `None` if it is not
    there or unreadable."""
    hive, _, subkey = key.partition("\\")
    try:
        with winreg.OpenKey(_HIVES[hive], subkey) as handle:
            value, _ = winreg.QueryValueEx(handle, name)
    except OSError:
        return None
    return value if isinstance(value, str) else None


def _expand(value: str) -> str:
    """`%NAME%` references expanded (registry values are often `REG_EXPAND_SZ`)."""
    return os.path.expandvars(value)


class WindowsLauncher:
    def __init__(
        self,
        *,
        popen: Callable[..., Any] = subprocess.Popen,
        processes: Callable[..., Iterable[Any]] = psutil.process_iter,
        read_registry: Callable[[str, str], str | None] = _read_registry,
    ) -> None:
        self._popen = popen
        self._processes = processes
        self._read_registry = read_registry

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,  # Windows has no login shell: ignored
    ) -> None:
        """Starts a program detached and returns once it is known whether it started.

        `argv[0]` is found in `PATH` (`PATHEXT` applies; the `PATH` of `env` when it sets one). A
        batch file runs through `cmd.exe`, only with arguments `cmd.exe` cannot interpret. Exiting
        within `LAUNCH_CHECK_S` with a code other than 0 is `LaunchError`.
        """
        if not argv:
            raise ValueError("argv nie może być pusty")
        name = ntpath.basename(argv[0])
        child_env = None if env is None else launcher_logic.merge_env(os.environ, env)
        path = None if child_env is None else _path_of(child_env)
        resolved = shutil.which(argv[0], path=path)
        if resolved is None:
            raise LaunchError(f"Nie znaleziono programu {name} w PATH")
        command: str | list[str] = [resolved, *argv[1:]]
        if launcher_logic.needs_cmd(resolved):
            if not launcher_logic.cmd_safe(argv[1:]):
                raise LaunchError(f"Program {name}: argument niedozwolony dla skryptu .cmd")
            command = launcher_logic.cmd_command(resolved, argv[1:])
        try:
            process = self._popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=child_env,
                creationflags=_CREATION_FLAGS,
            )
        except OSError:
            raise LaunchError(f"Nie udało się uruchomić programu {name}") from None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + LAUNCH_CHECK_S
        while True:
            code = process.poll()
            if code is not None:
                break
            if loop.time() >= deadline:
                return  # still running: the process is left alone
            await asyncio.sleep(_POLL_S)
        if code != 0:
            raise LaunchError(f"Program {name} zakończył się kodem {code} zaraz po uruchomieniu")

    async def is_running(self, name: str) -> bool:
        """Whether a process of the current user has this name (case and `.exe` ignored)."""
        try:
            names = await asyncio.to_thread(self._user_process_names)
        except Exception as exc:
            raise ProcessCheckError(f"psutil: {type(exc).__name__}") from None
        return any(launcher_logic.same_process(name, candidate) for candidate in names)

    def process_names(self) -> set[str]:
        """Names of the current user's processes without `.exe` (a hint for `doctor`, so a
        failure gives none)."""
        try:
            return {launcher_logic.process_name(name) for name in self._user_process_names()}
        except Exception:
            return set()

    def _user_process_names(self) -> list[str]:
        """Names of the current user's processes; psutil gives `None` for what it may not read."""
        user = os.environ.get("USERNAME", "")
        names: list[str] = []
        for process in self._processes(["name", "username"]):
            info = process.info
            name = info.get("name")
            if name and launcher_logic.same_user(info.get("username"), user):
                names.append(name)
        return names

    async def service_path(self) -> str | None:
        """`PATH` of a task started at logon: the machine's entries, then the user's (registry)."""
        machine = self._read_registry(_MACHINE_ENVIRONMENT, "Path")
        user = self._read_registry(_USER_ENVIRONMENT, "Path")
        if machine is None and user is None:
            return None
        return launcher_logic.merge_path(_expand(machine or ""), _expand(user or ""))

    async def program_problem(self, program: str, path: str) -> str | None:
        """Problem when `program` is not found in `path` (as `launch` would find it)."""
        if shutil.which(program, path=path) is None:
            return f"{program}: nie ma w PATH"
        return None

    def browser_command(self) -> list[str] | None:
        """Chrome, else Edge, from App Paths (the user's installation before the machine's)."""
        chrome = self._app_path("chrome.exe")
        return launcher_logic.pick_browser(chrome, self._app_path("msedge.exe"))

    def _app_path(self, exe: str) -> str | None:
        for hive in ("HKCU", "HKLM"):
            value = self._read_registry(f"{hive}\\{_APP_PATHS}\\{exe}", "")
            if value and (path := _expand(value).strip().strip('"')):
                return path
        return None


def _path_of(env: Mapping[str, str]) -> str | None:
    """The `PATH` of an environment, whatever the case of its name."""
    return next((value for name, value in env.items() if name.casefold() == "path"), None)
