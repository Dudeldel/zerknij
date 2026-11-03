"""Pure logic of the Task Scheduler service (`service_logic`), tested on both systems."""

from pathlib import Path

from tests.helpers.doctor_lines import line
from zerknij.i18n import load_texts
from zerknij.platform.windows import service_logic
from zerknij.platform.windows.service_logic import (
    TaskSpec,
    scheduler_unavailable_check,
    task_check,
    task_missing_check,
    task_spec,
)

NAME = "usługa (Harmonogram zadań)"


def test_task_spec_runs_pythonw_with_utf8_mode() -> None:
    executable = Path("venv") / "Scripts" / "pythonw.exe"
    spec = task_spec(executable, r"PC\ala")
    assert spec == TaskSpec(
        executable=executable,
        arguments="-s -X utf8 -m zerknij run",
        working_dir=Path("venv") / "Scripts",
        user=r"PC\ala",
    )
    assert service_logic.TASK_NAME == "Zerknij"


def test_settings_constants() -> None:
    # Values of the Task Scheduler 2.0 enumerations, as used by the registration.
    assert service_logic.TASK_ACTION_EXEC == 0
    assert service_logic.TASK_TRIGGER_REGISTRATION == 7
    assert service_logic.TASK_TRIGGER_LOGON == 9
    assert service_logic.TASK_LOGON_INTERACTIVE_TOKEN == 3
    assert service_logic.TASK_RUNLEVEL_LUA == 0
    assert service_logic.TASK_INSTANCES_IGNORE_NEW == 2
    assert service_logic.TASK_CREATE_OR_UPDATE == 6
    # Restart on failure covers only a launch that fails (live check LS1); a process that ran and
    # exited is started again by the one-minute repetition of both triggers.
    assert service_logic.RESTART_INTERVAL == "PT1M"
    assert service_logic.RESTART_COUNT == 3
    assert service_logic.REPETITION_INTERVAL == "PT1M"
    assert service_logic.EXECUTION_TIME_LIMIT == "PT0S"
    texts = load_texts("pl")
    assert {state: texts.render(name) for state, name in service_logic.TASK_STATE.items()} == {
        0: "nieznany",
        1: "wyłączone",
        2: "w kolejce",
        3: "gotowe",
        4: "działa",
    }
    assert service_logic.TASK_STATE_RUNNING == 4
    assert service_logic.TASK_STATE_DISABLED == 1


def test_task_check_running() -> None:
    assert line(task_check(4, 0x41301)) == f"✔ {NAME}: zadanie Zerknij: działa"


def test_task_check_ready_with_result() -> None:
    assert line(task_check(3, 2)) == f"✘ {NAME}: zadanie Zerknij: gotowe, ostatni wynik 0x00000002"
    # `LastTaskResult` is a signed 32-bit value in COM.
    assert line(task_check(3, -1)) == (
        f"✘ {NAME}: zadanie Zerknij: gotowe, ostatni wynik 0xffffffff"
    )
    assert line(task_check(None, 0)) == (
        f"✘ {NAME}: zadanie Zerknij: nieznany, ostatni wynik 0x00000000"
    )
    assert line(task_check(9, 0)) == (
        f"✘ {NAME}: zadanie Zerknij: nieznany, ostatni wynik 0x00000000"
    )


def test_task_check_disabled_hint() -> None:
    assert line(task_check(1, 0)) == (
        f"✘ {NAME}: zadanie Zerknij: wyłączone, ostatni wynik 0x00000000"
        " (instalacja: zerknij install-service)"
    )


def test_missing_task_and_unavailable_scheduler() -> None:
    assert line(task_missing_check()) == (
        f"✘ {NAME}: brak zadania Zerknij (instalacja: zerknij install-service)"
    )
    assert line(scheduler_unavailable_check(0x80070005)) == (
        f"✘ {NAME}: Harmonogram zadań niedostępny (0x80070005)"
    )


def test_com_hresult_plain_shape() -> None:
    # A failed `CoCreateInstance`: the code is the first argument.
    args = (-2147221005, "Invalid class string", None, None)
    assert service_logic.com_hresult(args) == 0x800401F3
    assert service_logic.com_hresult((0x80070005,)) == 0x80070005


def test_com_hresult_dispatch_exception_uses_the_servers_scode() -> None:
    # A method raising through late-bound dispatch: DISP_E_EXCEPTION outside, the server's own code
    # at index 5 of the exception info (live: `GetTask` of a missing name).
    args = (-2147352567, "Exception occurred.", (0, None, None, None, 0, -2147024894), None)
    assert service_logic.com_hresult(args) == 0x80070002
    # Without a usable scode the outer code stays.
    for info in (None, (0, None, None, None, 0, 0), (0,), "text"):
        assert service_logic.com_hresult((-2147352567, "x", info, None)) == 0x80020009
    assert service_logic.com_hresult((-2147352567,)) == 0x80020009
    # Another outer code with exception info is not unwrapped.
    assert service_logic.com_hresult((-2147024809, "x", (0, None, None, None, 0, -1), None)) == (
        0x80070057
    )


# --- restart through Task Scheduler (settings plan S24, LR1-LR4) ---


def test_helper_argv_runs_the_helper_module_with_the_pids() -> None:
    executable = Path("C:/zerknij/daemon/.venv/Scripts/pythonw.exe")
    assert service_logic.helper_argv(executable, [41, 40]) == [
        str(executable),
        "-s",
        "-X",
        "utf8",
        "-m",
        "zerknij.platform.windows.restart_helper",
        "41",
        "40",
    ]


def test_is_task_process_matches_the_engine_pid_to_the_process_or_its_parent() -> None:
    # LR4: the task's EnginePID is the venv launcher, the parent of the Python process.
    assert service_logic.is_task_process([("Zerknij", 40)], pid=41, parent_pid=40)
    assert service_logic.is_task_process([("Zerknij", 41)], pid=41, parent_pid=40)
    assert not service_logic.is_task_process([("Zerknij", 7)], pid=41, parent_pid=40)
    assert not service_logic.is_task_process([("Inne", 40)], pid=41, parent_pid=40)
    assert not service_logic.is_task_process([], pid=41, parent_pid=None)


def test_helper_waits_for_every_pid_then_runs_the_task() -> None:
    alive = {41: 2, 40: 3}  # polls until each pid is gone
    events: list[str] = []
    now = [0.0]

    def is_alive(pid: int) -> bool:
        alive[pid] -= 1
        return alive[pid] > 0

    def sleep(seconds: float) -> None:
        events.append("sleep")
        now[0] += seconds

    finished = service_logic.wait_then_run(
        [41, 40],
        alive=is_alive,
        run=lambda: events.append("run"),
        sleep=sleep,
        now=lambda: now[0],
    )
    assert finished is True
    assert events[-1] == "run" and events.count("run") == 1


def test_helper_runs_the_task_after_the_timeout_too() -> None:
    """A daemon that does not exit in time: `Run` is then ignored by "ignore new instance", and
    the minute repetition is there anyway."""
    now = [0.0]
    ran: list[bool] = []

    def sleep(seconds: float) -> None:
        now[0] += seconds

    finished = service_logic.wait_then_run(
        [41],
        alive=lambda _pid: True,
        run=lambda: ran.append(True),
        sleep=sleep,
        now=lambda: now[0],
    )
    assert finished is False
    assert ran == [True]
    assert now[0] >= service_logic.HELPER_WAIT_S
