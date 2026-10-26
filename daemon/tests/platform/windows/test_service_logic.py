"""Pure logic of the Task Scheduler service (`service_logic`), tested on both systems."""

from pathlib import Path

from zerknij.platform.windows import service_logic
from zerknij.platform.windows.service_logic import TaskSpec, check_detail, task_spec


def test_task_spec_runs_pythonw_with_utf8_mode() -> None:
    executable = Path("venv") / "Scripts" / "pythonw.exe"
    spec = task_spec(executable, r"PC\ala")
    assert spec == TaskSpec(
        executable=executable,
        arguments="-X utf8 -m zerknij run",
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
    assert service_logic.TASK_STATE == {
        0: "nieznany",
        1: "wyłączone",
        2: "w kolejce",
        3: "gotowe",
        4: "działa",
    }
    assert service_logic.TASK_STATE_RUNNING == 4
    assert service_logic.TASK_STATE_DISABLED == 1


def test_check_detail_running() -> None:
    assert check_detail(4, 0x41301) == (True, "zadanie Zerknij: działa")


def test_check_detail_ready_with_result() -> None:
    assert check_detail(3, 2) == (False, "zadanie Zerknij: gotowe, ostatni wynik 0x00000002")
    # `LastTaskResult` is a signed 32-bit value in COM.
    assert check_detail(3, -1) == (False, "zadanie Zerknij: gotowe, ostatni wynik 0xffffffff")
    assert check_detail(None, 0) == (False, "zadanie Zerknij: nieznany, ostatni wynik 0x00000000")
    assert check_detail(9, 0) == (False, "zadanie Zerknij: nieznany, ostatni wynik 0x00000000")


def test_check_detail_disabled_hint() -> None:
    assert check_detail(1, 0) == (
        False,
        "zadanie Zerknij: wyłączone, ostatni wynik 0x00000000"
        " (instalacja: zerknij install-service)",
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
