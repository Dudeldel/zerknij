"""The Task Scheduler task of the daemon without COM: its spec, the Task Scheduler 2.0 constants
and the `doctor` text for a task state, tested on every system.

Live check W7 (LS1): the task's restart settings (`RestartInterval`, `RestartCount`) restart only a
launch that fails, never a process that ran and then exited with an error, crashed or was ended.
What brings the daemon back is a repetition every minute on both triggers with "ignore new
instance": while one instance runs the repetition starts nothing, and once it is gone the next
repetition starts it (without a limit, so a broken config is retried every minute).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TASK_NAME = "Zerknij"

# `-X utf8` (UTF-8 mode, as on Linux) and `-m zerknij run` of the venv's `pythonw.exe`.
ARGUMENTS = "-X utf8 -m zerknij run"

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

# `TASK_STATE`.
TASK_STATE: dict[int, str] = {
    0: "nieznany",
    1: "wyłączone",
    2: "w kolejce",
    3: "gotowe",
    4: "działa",
}
TASK_STATE_DISABLED = 1
TASK_STATE_RUNNING = 4

INSTALL_HINT = "(instalacja: zerknij install-service)"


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


def check_detail(state: int | None, last_result: int) -> tuple[bool, str]:
    """`doctor` verdict and text for the task's `State` and `LastTaskResult`."""
    if state == TASK_STATE_RUNNING:
        return True, f"zadanie {TASK_NAME}: {TASK_STATE[TASK_STATE_RUNNING]}"
    name = TASK_STATE.get(state if state is not None else 0, TASK_STATE[0])
    detail = f"zadanie {TASK_NAME}: {name}, ostatni wynik {hresult_text(last_result)}"
    if state == TASK_STATE_DISABLED:
        detail += f" {INSTALL_HINT}"
    return False, detail
