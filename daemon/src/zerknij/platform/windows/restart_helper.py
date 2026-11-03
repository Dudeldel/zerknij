"""Runs the daemon's Task Scheduler task again once the daemon has exited (settings plan S24).

`WindowsServiceInstaller.restart()` starts it detached as `pythonw.exe -s -X utf8 -m
zerknij.platform.windows.restart_helper <pid>...`; it waits for those processes (the daemon and
its venv launcher) and calls `Run` on the task. It has no output: a failure leaves the daemon to
the task's per-minute repetition.
"""

import sys

assert sys.platform == "win32"

import contextlib
import time

import psutil
import pywintypes
import win32com.client

from zerknij.platform.windows import service_logic


def _run_task() -> None:
    with contextlib.suppress(pywintypes.com_error):
        service = win32com.client.Dispatch("Schedule.Service")
        service.Connect()
        service.GetFolder("\\").GetTask(service_logic.TASK_NAME).Run(None)


def main(argv: list[str]) -> int:
    pids = [int(arg) for arg in argv if arg.isdigit()]
    service_logic.wait_then_run(
        pids, alive=psutil.pid_exists, run=_run_task, sleep=time.sleep, now=time.monotonic
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
