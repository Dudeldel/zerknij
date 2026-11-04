"""The daemon as a Task Scheduler task started at logon (`WindowsServiceInstaller`).

The task `Zerknij` lives in the root folder and runs as the current user with the interactive
token and the limited run level, so registering needs no elevation. A thin adapter over the
`Schedule.Service` COM object (injected as `connect`, so tests pass a fake); the task's shape and
the `doctor` texts are in `service_logic`. A COM error becomes a `ServiceError` with its hresult.
"""

import sys

assert sys.platform == "win32"

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil
import pythoncom
import pywintypes
import win32api
import win32com.client

from zerknij.core.checks import Check
from zerknij.platform import paths as platform_paths
from zerknij.platform.service import RestartBy, ServiceError
from zerknij.platform.windows import service_logic
from zerknij.platform.windows.service_logic import TASK_NAME, hresult_text, task_spec

ROOT_FOLDER = "\\"
HRESULT_NOT_FOUND = 0x80070002  # ERROR_FILE_NOT_FOUND: no task of that name
RPC_E_CHANGED_MODE = 0x80010106  # the thread is in another apartment already


def _ensure_com() -> None:
    """Joins the calling thread to COM. The panel asks the installer through `asyncio.to_thread`,
    and a pool thread starts without COM (`CO_E_NOTINITIALIZED`, so `runs_this_process()` was
    False and a save asked for a manual restart; installer plan I6). Never balanced: pool
    threads are reused until exit. A thread already in another apartment (the main thread,
    which pythoncom initialises) stays as it is."""
    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
    except pywintypes.com_error as exc:
        if _hresult(exc) != RPC_E_CHANGED_MODE:
            raise


def _connect() -> Any:
    _ensure_com()
    service = win32com.client.Dispatch("Schedule.Service")
    service.Connect()
    return service


def _current_user() -> str:
    """`DOMAIN\\user` of this process."""
    return str(win32api.GetUserNameEx(win32api.NameSamCompatible))


def _hresult(exc: pywintypes.com_error) -> int:
    return service_logic.com_hresult(exc.args)


# LR1: the helper must outlive this process, also when Task Scheduler ends the task's job.
_HELPER_FLAGS = (
    subprocess.DETACHED_PROCESS
    | subprocess.CREATE_NEW_PROCESS_GROUP
    | subprocess.CREATE_BREAKAWAY_FROM_JOB
)


def _spawn_detached(argv: list[str]) -> None:
    """Starts `argv` detached; without breakaway when the job forbids it (the per-minute
    repetition still brings the daemon back then)."""
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    try:
        subprocess.Popen(argv, creationflags=_HELPER_FLAGS, **kwargs)
    except PermissionError:
        subprocess.Popen(
            argv, creationflags=_HELPER_FLAGS & ~subprocess.CREATE_BREAKAWAY_FROM_JOB, **kwargs
        )


def _process_ids() -> tuple[int, int | None]:
    """This process's id and its parent's (the venv launcher under the task, LR4)."""
    return os.getpid(), psutil.Process().ppid()


def _executable() -> Path:
    return platform_paths.daemon_executable(Path(sys.prefix))


class WindowsServiceInstaller:
    def __init__(
        self,
        *,
        connect: Callable[[], Any] = _connect,
        user: Callable[[], str] = _current_user,
        spawn: Callable[[list[str]], None] = _spawn_detached,
        process_ids: Callable[[], tuple[int, int | None]] = _process_ids,
        executable: Callable[[], Path] = _executable,
    ) -> None:
        self._connect = connect
        self._user = user
        self._spawn = spawn
        self._process_ids = process_ids
        self._executable = executable

    def install(self, executable: Path) -> list[str]:
        if not executable.exists():
            raise ServiceError(f"Brak {executable}; uruchom najpierw `uv sync` w katalogu projektu")
        spec = task_spec(executable, self._user())
        try:
            service = self._connect()
            task = self._register(service, spec)
            # The new definition applies to the next start, so an instance of the old one is
            # ended first (registering also starts the task through its registration trigger;
            # "ignore new instance" makes the explicit run harmless in that case).
            if task.State == service_logic.TASK_STATE_RUNNING:
                task.Stop(0)
            task.Run(None)
        except pywintypes.com_error as exc:
            raise ServiceError(f"Harmonogram zadań: błąd {hresult_text(_hresult(exc))}") from None
        return ["Zainstalowano zadanie Zerknij w Harmonogramie zadań i uruchomiono daemona"]

    def start(self) -> list[str]:
        try:
            task = self._find_task(self._connect())
            if task is None:
                return []
            # "Ignore new instance": a running daemon makes this a no-op.
            task.Run(None)
        except pywintypes.com_error as exc:
            raise ServiceError(f"Harmonogram zadań: błąd {hresult_text(_hresult(exc))}") from None
        return [f"Uruchomiono zadanie {TASK_NAME}"]

    def stop(self) -> list[str]:
        try:
            task = self._find_task(self._connect())
            if task is None:
                return []
            # Disabled first: the per-minute repetition and the logon trigger would start the
            # daemon again at once. `install` registers the task enabled again.
            task.Enabled = False
            # By running instances, not by `State`: a disabled task may report "disabled" while
            # an instance still runs.
            if task.GetInstances(0).Count == 0:
                return []
            task.Stop(0)
        except pywintypes.com_error as exc:
            raise ServiceError(f"Harmonogram zadań: błąd {hresult_text(_hresult(exc))}") from None
        return [f"Zatrzymano zadanie {TASK_NAME}"]

    def uninstall(self) -> list[str]:
        try:
            self.stop()  # disables the task and ends a running instance
        except ServiceError:
            # The program files go anyway, and a leftover task would try to start a missing
            # executable every minute: delete it still, and report the stop error.
            try:
                self._delete_task()
            except ServiceError:
                pass
            raise
        return self._delete_task()

    def _delete_task(self) -> list[str]:
        try:
            service = self._connect()
            if self._find_task(service) is None:
                return []
            try:
                service.GetFolder(ROOT_FOLDER).DeleteTask(TASK_NAME, 0)
            except pywintypes.com_error as exc:
                if _hresult(exc) != HRESULT_NOT_FOUND:  # already gone: the goal is reached
                    raise
        except pywintypes.com_error as exc:
            raise ServiceError(f"Harmonogram zadań: błąd {hresult_text(_hresult(exc))}") from None
        return [f"Usunięto zadanie {TASK_NAME} z Harmonogramu zadań"]

    def legacy_installed(self) -> bool:
        return False

    def legacy_location(self) -> str:
        return ""

    def retire_legacy(self) -> list[str]:
        return []

    def runs_this_process(self) -> bool:
        """The running `Zerknij` task's `EnginePID` is this process or its parent (LR4);
        False when Task Scheduler cannot be asked."""
        pid, parent = self._process_ids()
        try:
            running = [
                (str(task.Name), int(task.EnginePID))
                for task in self._connect().GetRunningTasks(service_logic.TASK_ENUM_HIDDEN)
            ]
        except pywintypes.com_error:
            return False
        return service_logic.is_task_process(running, pid=pid, parent_pid=parent)

    def restart(self) -> RestartBy:
        """Starts the detached helper that runs the task once this process and its launcher
        have exited (LR1-LR3); the daemon then stops by itself with code 0."""
        pid, parent = self._process_ids()
        pids = [pid] if parent is None else [pid, parent]
        try:
            self._spawn(service_logic.helper_argv(self._executable(), pids))
        except OSError as exc:
            raise ServiceError(
                f"Nie można uruchomić pomocnika restartu ({type(exc).__name__})"
            ) from None
        return "self"

    async def diagnose(self) -> list[Check]:
        return [self._check_task()]

    def _find_task(self, service: Any) -> Any | None:
        """The registered task, `None` when there is none; other COM errors propagate."""
        try:
            return service.GetFolder(ROOT_FOLDER).GetTask(TASK_NAME)
        except pywintypes.com_error as exc:
            if _hresult(exc) == HRESULT_NOT_FOUND:
                return None
            raise

    def _register(self, service: Any, spec: service_logic.TaskSpec) -> Any:
        folder = service.GetFolder(ROOT_FOLDER)
        definition = service.NewTask(0)
        principal = definition.Principal
        principal.UserId = spec.user
        principal.LogonType = service_logic.TASK_LOGON_INTERACTIVE_TOKEN
        principal.RunLevel = service_logic.TASK_RUNLEVEL_LUA
        # Both triggers repeat every minute without an end (no `Duration`): a repetition that
        # finds the daemon running starts nothing, and one that finds it gone starts it. A logon
        # trigger's repetition begins only at the next logon, so the registration trigger starts
        # it at install time.
        logon = definition.Triggers.Create(service_logic.TASK_TRIGGER_LOGON)
        logon.UserId = spec.user
        registration = definition.Triggers.Create(service_logic.TASK_TRIGGER_REGISTRATION)
        for trigger in (logon, registration):
            trigger.Repetition.Interval = service_logic.REPETITION_INTERVAL
            trigger.Repetition.StopAtDurationEnd = False
        action = definition.Actions.Create(service_logic.TASK_ACTION_EXEC)
        action.Path = str(spec.executable)
        action.Arguments = spec.arguments
        action.WorkingDirectory = str(spec.working_dir)
        settings = definition.Settings
        settings.RestartInterval = service_logic.RESTART_INTERVAL
        settings.RestartCount = service_logic.RESTART_COUNT
        settings.ExecutionTimeLimit = service_logic.EXECUTION_TIME_LIMIT
        settings.DisallowStartIfOnBatteries = False
        settings.StopIfGoingOnBatteries = False
        settings.MultipleInstances = service_logic.TASK_INSTANCES_IGNORE_NEW
        settings.Enabled = True
        return folder.RegisterTaskDefinition(
            TASK_NAME,
            definition,
            service_logic.TASK_CREATE_OR_UPDATE,
            spec.user,
            None,
            service_logic.TASK_LOGON_INTERACTIVE_TOKEN,
            None,
        )

    def _check_task(self) -> Check:
        try:
            folder = self._connect().GetFolder(ROOT_FOLDER)
            task = folder.GetTask(TASK_NAME)
            return service_logic.task_check(int(task.State), int(task.LastTaskResult))
        except pywintypes.com_error as exc:
            hresult = _hresult(exc)
            if hresult == HRESULT_NOT_FOUND:
                return service_logic.task_missing_check()
            return service_logic.scheduler_unavailable_check(hresult)
