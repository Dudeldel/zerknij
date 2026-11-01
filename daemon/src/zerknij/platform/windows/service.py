"""The daemon as a Task Scheduler task started at logon (`WindowsServiceInstaller`).

The task `Zerknij` lives in the root folder and runs as the current user with the interactive
token and the limited run level, so registering needs no elevation. A thin adapter over the
`Schedule.Service` COM object (injected as `connect`, so tests pass a fake); the task's shape and
the `doctor` texts are in `service_logic`. A COM error becomes a `ServiceError` with its hresult.
"""

import sys

assert sys.platform == "win32"

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pywintypes
import win32api
import win32com.client

from zerknij.core.checks import Check
from zerknij.platform.service import RestartBy, ServiceError
from zerknij.platform.windows import service_logic
from zerknij.platform.windows.service_logic import TASK_NAME, hresult_text, task_spec

ROOT_FOLDER = "\\"
HRESULT_NOT_FOUND = 0x80070002  # ERROR_FILE_NOT_FOUND: no task of that name


def _connect() -> Any:
    service = win32com.client.Dispatch("Schedule.Service")
    service.Connect()
    return service


def _current_user() -> str:
    """`DOMAIN\\user` of this process."""
    return str(win32api.GetUserNameEx(win32api.NameSamCompatible))


def _hresult(exc: pywintypes.com_error) -> int:
    return service_logic.com_hresult(exc.args)


class WindowsServiceInstaller:
    def __init__(
        self,
        *,
        connect: Callable[[], Any] = _connect,
        user: Callable[[], str] = _current_user,
    ) -> None:
        self._connect = connect
        self._user = user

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

    def legacy_installed(self) -> bool:
        return False

    def legacy_location(self) -> str:
        return ""

    def retire_legacy(self) -> list[str]:
        return []

    def runs_this_process(self) -> bool:
        # S24 (settings plan, LR4): tell the task's own process apart; until then "unknown".
        return False

    def restart(self) -> RestartBy:
        # S24 (settings plan, LR1-LR3): a detached helper that runs the task again after this
        # process exits.
        raise NotImplementedError("restart through Task Scheduler: settings plan S24")

    async def diagnose(self) -> list[Check]:
        return [self._check_task()]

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
