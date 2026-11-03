"""The Task Scheduler task of the daemon without COM: its spec, the Task Scheduler 2.0 constants
and the `doctor` line for a task state, tested on every system.

Live check W7 (LS1): the task's restart settings (`RestartInterval`, `RestartCount`) restart only a
launch that fails, never a process that ran and then exited with an error, crashed or was ended.
What brings the daemon back is a repetition every minute on both triggers with "ignore new
instance": while one instance runs the repetition starts nothing, and once it is gone the next
repetition starts it (without a limit, so a broken config is retried every minute).
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zerknij.core.checks import Check
from zerknij.core.i18n import Message, Param

TASK_NAME = "Zerknij"

# `-s` (no user site directory: a bundle's `._pth` does not turn it off), `-X utf8` (UTF-8 mode,
# as on Linux) and `-m zerknij run` of the venv's or the bundle's `pythonw.exe`.
ARGUMENTS = "-s -X utf8 -m zerknij run"

# ISO 8601 durations of the task settings.
RESTART_INTERVAL = "PT1M"
RESTART_COUNT = 3
REPETITION_INTERVAL = "PT1M"
EXECUTION_TIME_LIMIT = "PT0S"  # no limit

# Task Scheduler 2.0 enumerations.
TASK_ACTION_EXEC = 0
TASK_TRIGGER_REGISTRATION = 7
TASK_TRIGGER_LOGON = 9
TASK_LOGON_INTERACTIVE_TOKEN = 3
TASK_RUNLEVEL_LUA = 0
TASK_INSTANCES_IGNORE_NEW = 2
TASK_CREATE_OR_UPDATE = 6

# `TASK_STATE`, as `doctor` names it.
TASK_STATE: dict[int, Message] = {
    0: Message("check.task_state_unknown"),
    1: Message("check.task_state_disabled"),
    2: Message("check.task_state_queued"),
    3: Message("check.task_state_ready"),
    4: Message("check.task_state_running"),
}
TASK_STATE_DISABLED = 1
TASK_STATE_RUNNING = 4


@dataclass(frozen=True)
class TaskSpec:
    executable: Path
    arguments: str
    working_dir: Path
    user: str


def task_spec(executable: Path, user: str) -> TaskSpec:
    return TaskSpec(
        executable=executable,
        arguments=ARGUMENTS,
        working_dir=executable.parent,
        user=user,
    )


def hresult_text(hresult: int) -> str:
    """`0x80070005` for a signed or unsigned COM result."""
    return f"0x{hresult & 0xFFFFFFFF:08x}"


# A Task Scheduler method called through late-bound dispatch raises `com_error(DISP_E_EXCEPTION,
# text, excepinfo, None)`; the server's own code (`GetTask` of a missing name: 0x80070002) is the
# `scode` at this index of `excepinfo` (live check, W7 review). A failed `CoCreateInstance` gives
# the plain code as the first argument.
DISP_E_EXCEPTION = 0x80020009
_EXCEPINFO_ARG = 2
_EXCEPINFO_SCODE = 5


def com_hresult(args: Sequence[Any]) -> int:
    """The unsigned HRESULT of a `pywintypes.com_error` given its `args`."""
    outer = int(args[0]) & 0xFFFFFFFF
    if outer == DISP_E_EXCEPTION and len(args) > _EXCEPINFO_ARG:
        info = args[_EXCEPINFO_ARG]
        if isinstance(info, tuple) and len(info) > _EXCEPINFO_SCODE:
            scode = info[_EXCEPINFO_SCODE]
            if isinstance(scode, int) and scode & 0xFFFFFFFF:
                return scode & 0xFFFFFFFF
    return outer


def task_check(state: int | None, last_result: int) -> Check:
    """The `doctor` line for the task's `State` and `LastTaskResult`."""
    if state == TASK_STATE_RUNNING:
        running: dict[str, Param] = {"task": TASK_NAME, "state": TASK_STATE[TASK_STATE_RUNNING]}
        return Check("check_name.task_scheduler_service", True, "check.task_state", running)
    params: dict[str, Param] = {
        "task": TASK_NAME,
        "state": TASK_STATE.get(state if state is not None else 0, TASK_STATE[0]),
        "result": hresult_text(last_result),
    }
    if state == TASK_STATE_DISABLED:
        return Check(
            "check_name.task_scheduler_service",
            False,
            "check.task_state_result",
            params,
            hint_code="check.service_install_hint",
        )
    return Check("check_name.task_scheduler_service", False, "check.task_state_result", params)


def task_missing_check() -> Check:
    """The `doctor` line when there is no task of the daemon's name."""
    return Check(
        "check_name.task_scheduler_service",
        False,
        "check.task_missing",
        {"task": TASK_NAME},
        hint_code="check.service_install_hint",
    )


def scheduler_unavailable_check(hresult: int) -> Check:
    """The `doctor` line when Task Scheduler cannot be reached or read (its COM code)."""
    return Check(
        "check_name.task_scheduler_service",
        False,
        "check.task_scheduler_unavailable",
        {"error": hresult_text(hresult)},
    )


# --- restart after a settings save (settings plan S24) ---
#
# Live check LR1-LR4 (2026-11-01): a helper started with `DETACHED_PROCESS`,
# `CREATE_NEW_PROCESS_GROUP` and `CREATE_BREAKAWAY_FROM_JOB` outlives the task's process; once that
# process and its parent are gone, `IRegisteredTask.Run` starts a new instance at once (about
# 0.3 s; "ignore new instance" does not block it), and a run that exited with code 0 does not
# touch the repetition that brings back a killed daemon. The task's `EnginePID` is the venv's
# `pythonw.exe` launcher, the parent of the process that runs Python.

RESTART_HELPER_MODULE = "zerknij.platform.windows.restart_helper"
HELPER_WAIT_S = 30.0
HELPER_POLL_S = 0.1
TASK_ENUM_HIDDEN = 1  # `GetRunningTasks` flag: hidden tasks too


def helper_argv(executable: Path, pids: Sequence[int]) -> list[str]:
    """The helper's command: the venv's `pythonw.exe` with the pids it waits for."""
    return [str(executable), "-s", "-X", "utf8", "-m", RESTART_HELPER_MODULE, *map(str, pids)]


def is_task_process(
    running: Iterable[tuple[str, int]], *, pid: int, parent_pid: int | None
) -> bool:
    """Whether a running `Zerknij` task's engine is this process or its parent (`running`:
    `(name, EnginePID)` of every running task)."""
    own = {pid} if parent_pid is None else {pid, parent_pid}
    return any(name == TASK_NAME and engine in own for name, engine in running)


def wait_then_run(
    pids: Sequence[int],
    *,
    alive: Callable[[int], bool],
    run: Callable[[], None],
    sleep: Callable[[float], None],
    now: Callable[[], float],
    timeout: float = HELPER_WAIT_S,
) -> bool:
    """Waits until none of `pids` is alive (at most `timeout`), then runs the task; returns
    whether they all exited. The task runs after a timeout too: "ignore new instance" then makes
    the run harmless, and the per-minute repetition starts the daemon once it is gone."""
    deadline = now() + timeout
    exited = False
    while True:
        if not any(alive(pid) for pid in pids):
            exited = True
            break
        if now() >= deadline:
            break
        sleep(HELPER_POLL_S)
    run()
    return exited
