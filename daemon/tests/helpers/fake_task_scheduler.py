"""A fake `Schedule.Service` COM object that records what the installer does with it.

Windows only (it raises `pywintypes.com_error`). Definitions are plain namespaces: every attribute
the installer assigns stays readable, and `Triggers.Create` / `Actions.Create` hand out fresh
objects that the definition keeps.
"""

from types import SimpleNamespace
from typing import Any

import pywintypes

HRESULT_NOT_FOUND = -2147024894  # 0x80070002: the task does not exist
HRESULT_ACCESS_DENIED = -2147024891  # 0x80070005


DISP_E_EXCEPTION = -2147352567  # 0x80020009


def com_error(hresult: int, message: str = "COM") -> pywintypes.com_error:
    """The plain shape: what a failed `CoCreateInstance` (the connection) gives."""
    return pywintypes.com_error(hresult, message, None, None)


def dispatch_error(hresult: int) -> pywintypes.com_error:
    """The shape of an error a Task Scheduler method raises through late-bound dispatch (seen live
    with `GetTask` of a missing name): the outer code is `DISP_E_EXCEPTION`, the server's own code
    is the `scode` at index 5 of the exception info.
    """
    return pywintypes.com_error(
        DISP_E_EXCEPTION, "Exception occurred.", (0, None, None, None, 0, hresult), None
    )


class _Collection:
    def __init__(self) -> None:
        self.items: list[SimpleNamespace] = []

    def Create(self, kind: int) -> SimpleNamespace:
        item = SimpleNamespace(Type=kind, Repetition=SimpleNamespace())
        self.items.append(item)
        return item


class FakeDefinition:
    def __init__(self) -> None:
        self.Principal = SimpleNamespace()
        self.Settings = SimpleNamespace()
        self.Triggers = _Collection()
        self.Actions = _Collection()


class FakeTask:
    def __init__(self, calls: list[tuple[Any, ...]], *, state: int = 3, last_result: int = 0):
        self._calls = calls
        self.State = state
        self._enabled = True
        self.LastTaskResult = last_result
        self.Definition: FakeDefinition | None = None
        self.stop_error: Exception | None = None
        self.run_error: Exception | None = None
        # Running instances; `None`: one when the state says "running", else none.
        self.instances: int | None = None

    @property
    def Enabled(self) -> bool:
        return self._enabled

    @Enabled.setter
    def Enabled(self, value: bool) -> None:
        self._calls.append(("enabled", value))
        self._enabled = value

    def Run(self, params: object) -> None:
        self._calls.append(("run", params))
        if self.run_error is not None:
            raise self.run_error

    def GetInstances(self, flags: int) -> SimpleNamespace:
        """An `IRunningTaskCollection`: only its `Count`."""
        self._calls.append(("get_instances", flags))
        if self.instances is not None:
            return SimpleNamespace(Count=self.instances)
        return SimpleNamespace(Count=1 if self.State == 4 else 0)

    def Stop(self, flags: int) -> None:
        self._calls.append(("stop", flags))
        if self.stop_error is not None:
            raise self.stop_error
        self.State = 3  # ready: no instance runs any more
        self.instances = 0


class FakeFolder:
    def __init__(self, service: "FakeScheduleService") -> None:
        self._service = service

    def RegisterTaskDefinition(
        self,
        name: str,
        definition: FakeDefinition,
        flags: int,
        user: str,
        password: object,
        logon_type: int,
        sddl: object,
    ) -> FakeTask:
        service = self._service
        service.calls.append(("register", name, flags, user, password, logon_type, sddl))
        if service.register_error is not None:
            raise service.register_error
        task = service.tasks.get(name) or FakeTask(service.calls)
        task.Definition = definition
        # Registering applies the definition's settings, `Enabled` included (not recorded as a
        # call: it is not a property assignment on the task).
        task._enabled = bool(getattr(definition.Settings, "Enabled", True))
        service.tasks[name] = task
        service.registered.append(definition)
        return task

    def DeleteTask(self, name: str, flags: int) -> None:
        service = self._service
        service.calls.append(("delete_task", name, flags))
        if service.delete_task_error is not None:
            raise service.delete_task_error
        if service.tasks.pop(name.lstrip("\\"), None) is None:
            raise dispatch_error(HRESULT_NOT_FOUND)

    def GetTask(self, name: str) -> FakeTask:
        self._service.calls.append(("get_task", name))
        if self._service.get_task_error is not None:
            raise self._service.get_task_error
        task = self._service.tasks.get(name.lstrip("\\"))
        if task is None:
            raise dispatch_error(HRESULT_NOT_FOUND)
        return task


class FakeScheduleService:
    """What `connect()` returns: connected, with `tasks` by name in the root folder."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.tasks: dict[str, FakeTask] = {}
        self.registered: list[FakeDefinition] = []
        self.register_error: Exception | None = None
        self.get_task_error: Exception | None = None
        self.delete_task_error: Exception | None = None
        self.running: list[SimpleNamespace] = []
        self.running_error: Exception | None = None

    def add_task(self, name: str, *, state: int = 3, last_result: int = 0) -> FakeTask:
        task = FakeTask(self.calls, state=state, last_result=last_result)
        self.tasks[name] = task
        return task

    def GetFolder(self, path: str) -> FakeFolder:
        self.calls.append(("get_folder", path))
        return FakeFolder(self)

    def GetRunningTasks(self, flags: int) -> list[SimpleNamespace]:
        self.calls.append(("get_running_tasks", flags))
        if self.running_error is not None:
            raise self.running_error
        return list(self.running)

    def NewTask(self, flags: int) -> FakeDefinition:
        self.calls.append(("new_task", flags))
        return FakeDefinition()


def running_task(name: str, engine_pid: int) -> SimpleNamespace:
    """An `IRunningTask` as `GetRunningTasks` lists it."""
    return SimpleNamespace(Name=name, EnginePID=engine_pid)
