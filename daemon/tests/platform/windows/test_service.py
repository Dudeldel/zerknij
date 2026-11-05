"""The Task Scheduler service installer (`WindowsServiceInstaller`) on a fake `Schedule.Service`."""

import asyncio
import threading
from collections.abc import Callable
from pathlib import Path

import pytest
import pythoncom
import pywintypes
import win32com.client

from tests.helpers.doctor_lines import lines
from tests.helpers.fake_task_scheduler import (
    HRESULT_ACCESS_DENIED,
    HRESULT_NOT_FOUND,
    FakeScheduleService,
    com_error,
    dispatch_error,
    running_task,
)
from zerknij.core.checks import Check
from zerknij.platform.service import ServiceError, ServiceInstaller
from zerknij.platform.windows import service as service_module
from zerknij.platform.windows import service_logic
from zerknij.platform.windows.service import WindowsServiceInstaller

pytestmark = pytest.mark.windows_only

USER = r"PC\ala"
CHECK_NAME = "usługa (Harmonogram zadań)"
INSTALL_HINT = "(instalacja: zerknij install-service)"


def make(service: FakeScheduleService) -> WindowsServiceInstaller:
    return WindowsServiceInstaller(connect=lambda: service, user=lambda: USER)


@pytest.fixture
def executable(tmp_path: Path) -> Path:
    scripts = tmp_path / "venv" / "Scripts"
    scripts.mkdir(parents=True)
    path = scripts / "pythonw.exe"
    path.write_bytes(b"")
    return path


def names(service: FakeScheduleService) -> list[str]:
    return [call[0] for call in service.calls]


def test_install_registers_logon_task_with_settings(executable: Path) -> None:
    service = FakeScheduleService()
    report = make(service).install(executable)
    assert report == ["Zainstalowano zadanie Zerknij w Harmonogramie zadań i uruchomiono daemona"]
    assert ("get_folder", "\\") in service.calls
    assert (
        "register",
        "Zerknij",
        service_logic.TASK_CREATE_OR_UPDATE,
        USER,
        None,
        service_logic.TASK_LOGON_INTERACTIVE_TOKEN,
        None,
    ) in service.calls
    (definition,) = service.registered
    principal = definition.Principal
    assert principal.UserId == USER
    assert principal.LogonType == service_logic.TASK_LOGON_INTERACTIVE_TOKEN
    assert principal.RunLevel == service_logic.TASK_RUNLEVEL_LUA
    # Two triggers: the logon of this user, and the registration (so that the repetition starts
    # at install time and not only at the next logon). Both repeat every minute without an end:
    # that is what brings the daemon back after it exited (LS1: restart on failure does not).
    logon, registration = definition.Triggers.items
    assert logon.Type == service_logic.TASK_TRIGGER_LOGON
    assert logon.UserId == USER
    assert registration.Type == service_logic.TASK_TRIGGER_REGISTRATION
    for trigger in (logon, registration):
        assert trigger.Repetition.Interval == "PT1M"
        assert trigger.Repetition.StopAtDurationEnd is False
        assert not hasattr(trigger.Repetition, "Duration")
    (action,) = definition.Actions.items
    assert action.Type == service_logic.TASK_ACTION_EXEC
    assert action.Path == str(executable)
    assert action.Arguments == "-s -X utf8 -m zerknij run"
    assert action.WorkingDirectory == str(executable.parent)
    settings = definition.Settings
    assert settings.RestartInterval == "PT1M"
    assert settings.RestartCount == 3
    assert settings.ExecutionTimeLimit == "PT0S"
    assert settings.DisallowStartIfOnBatteries is False
    assert settings.StopIfGoingOnBatteries is False
    assert settings.MultipleInstances == service_logic.TASK_INSTANCES_IGNORE_NEW
    assert settings.Enabled is True
    # Not running (state "gotowe"): nothing to stop, then the run.
    assert [call for call in service.calls if call[0] in ("stop", "run")] == [("run", None)]


def test_install_restarts_running_task(executable: Path) -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING)
    make(service).install(executable)
    steps = [call for call in service.calls if call[0] in ("register", "stop", "run")]
    assert [step[0] for step in steps] == ["register", "stop", "run"]
    assert ("stop", 0) in service.calls
    assert ("run", None) in service.calls


def test_missing_executable(tmp_path: Path) -> None:
    service = FakeScheduleService()
    missing = tmp_path / "Scripts" / "pythonw.exe"
    with pytest.raises(ServiceError) as caught:
        make(service).install(missing)
    assert caught.value.message == (
        f"Brak {missing}; uruchom najpierw `uv sync` w katalogu projektu"
    )
    assert service.calls == []


def test_com_error_is_service_error_with_hresult(executable: Path) -> None:
    service = FakeScheduleService()
    service.register_error = dispatch_error(HRESULT_ACCESS_DENIED)
    with pytest.raises(ServiceError) as caught:
        make(service).install(executable)
    assert caught.value.message == "Harmonogram zadań: błąd 0x80070005"

    def refuse() -> FakeScheduleService:
        raise com_error(-2147221005)  # 0x800401F3, e.g. an unknown class

    with pytest.raises(ServiceError) as caught:
        WindowsServiceInstaller(connect=refuse, user=lambda: USER).install(executable)
    assert caught.value.message == "Harmonogram zadań: błąd 0x800401f3"


def test_start_runs_task() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij", state=3)
    assert make(service).start() == ["Uruchomiono zadanie Zerknij"]
    assert ("run", None) in service.calls
    assert not {"register", "stop", "enabled", "delete_task"} & set(names(service))


def test_start_missing_task_is_noop() -> None:
    service = FakeScheduleService()
    assert make(service).start() == []
    assert "run" not in names(service)


def test_start_com_error() -> None:
    service = FakeScheduleService()
    task = service.add_task("Zerknij", state=3)
    task.run_error = dispatch_error(HRESULT_ACCESS_DENIED)
    with pytest.raises(ServiceError) as caught:
        make(service).start()
    assert caught.value.message == "Harmonogram zadań: błąd 0x80070005"
    service.get_task_error = dispatch_error(HRESULT_ACCESS_DENIED)
    with pytest.raises(ServiceError) as caught:
        make(service).start()
    assert caught.value.message == "Harmonogram zadań: błąd 0x80070005"

    def refuse() -> FakeScheduleService:
        raise com_error(-2147221005)

    with pytest.raises(ServiceError) as caught:
        WindowsServiceInstaller(connect=refuse, user=lambda: USER).start()
    assert caught.value.message == "Harmonogram zadań: błąd 0x800401f3"


def test_stop_running_task() -> None:
    service = FakeScheduleService()
    task = service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING)
    assert make(service).stop() == ["Zatrzymano zadanie Zerknij"]
    assert ("stop", 0) in service.calls
    assert task.State != service_logic.TASK_STATE_RUNNING
    assert "delete_task" not in names(service)
    assert "register" not in names(service)


def test_stop_ready_task_is_noop() -> None:
    service = FakeScheduleService()
    task = service.add_task("Zerknij", state=3)
    assert make(service).stop() == []  # still disabled: it must not start again
    assert "stop" not in names(service)
    assert task.Enabled is False


def test_stop_disables_task_before_stopping() -> None:
    service = FakeScheduleService()
    task = service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING)
    make(service).stop()
    steps = [call for call in service.calls if call[0] in ("enabled", "stop")]
    assert steps == [("enabled", False), ("stop", 0)]
    assert task.Enabled is False


def test_stop_disabled_task_with_running_instance_is_stopped() -> None:
    service = FakeScheduleService()
    task = service.add_task("Zerknij", state=service_logic.TASK_STATE_DISABLED)
    task.instances = 1  # disabled, yet an instance still runs
    assert make(service).stop() == ["Zatrzymano zadanie Zerknij"]
    assert ("stop", 0) in service.calls
    assert task.instances == 0


def test_install_reenables_a_disabled_task(executable: Path) -> None:
    service = FakeScheduleService()
    task = service.add_task("Zerknij", state=3)
    installer = make(service)
    installer.stop()
    assert task.Enabled is False
    installer.install(executable)
    assert task.Enabled is True
    assert ("run", None) in service.calls


def test_stop_missing_task_is_noop() -> None:
    service = FakeScheduleService()
    assert make(service).stop() == []
    assert "stop" not in names(service)


def test_stop_com_error() -> None:
    service = FakeScheduleService()
    task = service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING)
    task.stop_error = dispatch_error(HRESULT_ACCESS_DENIED)
    with pytest.raises(ServiceError) as caught:
        make(service).stop()
    assert caught.value.message == "Harmonogram zadań: błąd 0x80070005"
    service.get_task_error = dispatch_error(HRESULT_ACCESS_DENIED)
    with pytest.raises(ServiceError) as caught:
        make(service).stop()
    assert caught.value.message == "Harmonogram zadań: błąd 0x80070005"


def test_uninstall_deletes_task() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING)
    assert make(service).uninstall() == ["Usunięto zadanie Zerknij z Harmonogramu zadań"]
    steps = [call for call in service.calls if call[0] in ("stop", "delete_task")]
    assert steps == [("stop", 0), ("delete_task", "Zerknij", 0)]
    assert "Zerknij" not in service.tasks


def test_uninstall_disables_before_stop_and_delete() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING)
    make(service).uninstall()
    steps = [call for call in service.calls if call[0] in ("enabled", "stop", "delete_task")]
    assert steps == [("enabled", False), ("stop", 0), ("delete_task", "Zerknij", 0)]


def test_uninstall_deletes_task_even_when_stop_fails() -> None:
    service = FakeScheduleService()
    task = service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING)
    task.stop_error = dispatch_error(HRESULT_ACCESS_DENIED)
    with pytest.raises(ServiceError) as caught:
        make(service).uninstall()
    assert caught.value.message == "Harmonogram zadań: błąd 0x80070005"
    assert ("delete_task", "Zerknij", 0) in service.calls
    assert "Zerknij" not in service.tasks


def test_uninstall_reports_the_stop_error_when_delete_fails_too() -> None:
    service = FakeScheduleService()
    task = service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING)
    task.stop_error = dispatch_error(HRESULT_ACCESS_DENIED)
    service.delete_task_error = dispatch_error(HRESULT_NOT_FOUND + 1)
    with pytest.raises(ServiceError) as caught:
        make(service).uninstall()
    assert caught.value.message == "Harmonogram zadań: błąd 0x80070005"
    assert ("delete_task", "Zerknij", 0) in service.calls


def test_uninstall_ready_task_is_deleted_without_stop() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij", state=3)
    assert make(service).uninstall() == ["Usunięto zadanie Zerknij z Harmonogramu zadań"]
    assert "stop" not in names(service)
    assert ("delete_task", "Zerknij", 0) in service.calls


def test_uninstall_missing_task_is_noop() -> None:
    service = FakeScheduleService()
    assert make(service).uninstall() == []
    assert "delete_task" not in names(service)


def test_uninstall_com_error() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij")
    service.delete_task_error = dispatch_error(HRESULT_ACCESS_DENIED)
    with pytest.raises(ServiceError) as caught:
        make(service).uninstall()
    assert caught.value.message == "Harmonogram zadań: błąd 0x80070005"
    assert "Zerknij" in service.tasks


def test_uninstall_task_gone_meanwhile_is_not_an_error() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij")
    service.delete_task_error = dispatch_error(HRESULT_NOT_FOUND)
    assert make(service).uninstall() == ["Usunięto zadanie Zerknij z Harmonogramu zadań"]


def diagnose(service: FakeScheduleService) -> list[Check]:
    return asyncio.run(make(service).diagnose())


def test_diagnose_running() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING, last_result=0x41301)
    assert lines(diagnose(service)) == [f"✔ {CHECK_NAME}: zadanie Zerknij: działa"]
    # A read only: nothing is registered, run or stopped.
    assert names(service).count("register") == 0
    assert "run" not in names(service)
    assert "stop" not in names(service)


def test_diagnose_stopped_task_shows_state_and_last_result() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij", state=3, last_result=2)
    assert lines(diagnose(service)) == [
        f"✘ {CHECK_NAME}: zadanie Zerknij: gotowe, ostatni wynik 0x00000002"
    ]
    service.add_task("Zerknij", state=1, last_result=0)
    assert lines(diagnose(service)) == [
        f"✘ {CHECK_NAME}: zadanie Zerknij: wyłączone, ostatni wynik 0x00000000 {INSTALL_HINT}"
    ]


def test_diagnose_missing_task() -> None:
    assert lines(diagnose(FakeScheduleService())) == [
        f"✘ {CHECK_NAME}: brak zadania Zerknij {INSTALL_HINT}"
    ]


def test_diagnose_scheduler_unavailable() -> None:
    def refuse() -> FakeScheduleService:
        raise com_error(-2147221005)

    installer = WindowsServiceInstaller(connect=refuse, user=lambda: USER)
    assert lines(asyncio.run(installer.diagnose())) == [
        f"✘ {CHECK_NAME}: Harmonogram zadań niedostępny (0x800401f3)"
    ]
    # Any other failure of the task read is "unavailable" too, with its code.
    service = FakeScheduleService()
    service.get_task_error = dispatch_error(HRESULT_ACCESS_DENIED)
    assert lines(diagnose(service)) == [
        f"✘ {CHECK_NAME}: Harmonogram zadań niedostępny (0x80070005)"
    ]


def test_no_legacy_on_windows() -> None:
    installer: ServiceInstaller = make(FakeScheduleService())
    assert installer.legacy_installed() is False
    assert installer.legacy_location() == ""
    assert installer.retire_legacy() == []


# --- restart (settings plan S24) ---


def restarting(
    service: FakeScheduleService, spawned: list[list[str]], *, pid: int = 41, parent: int = 40
) -> WindowsServiceInstaller:
    return WindowsServiceInstaller(
        connect=lambda: service,
        user=lambda: USER,
        spawn=spawned.append,
        process_ids=lambda: (pid, parent),
        executable=lambda: Path("C:/z/.venv/Scripts/pythonw.exe"),
    )


def test_restart_spawns_detached_helper_and_returns_self() -> None:
    spawned: list[list[str]] = []
    assert restarting(FakeScheduleService(), spawned).restart() == "self"
    assert spawned == [service_logic.helper_argv(Path("C:/z/.venv/Scripts/pythonw.exe"), [41, 40])]


def test_restart_spawn_failure_is_service_error() -> None:
    def spawn(_argv: list[str]) -> None:
        raise OSError("nope")

    installer = WindowsServiceInstaller(
        connect=FakeScheduleService,
        user=lambda: USER,
        spawn=spawn,
        process_ids=lambda: (41, 40),
        executable=lambda: Path("C:/z/pythonw.exe"),
    )
    with pytest.raises(ServiceError) as info:
        installer.restart()
    assert info.value.message == "Nie można uruchomić pomocnika restartu (OSError)"


def test_runs_this_process_per_lr4() -> None:
    service = FakeScheduleService()
    service.running = [running_task("Zerknij", 40)]
    assert restarting(service, []).runs_this_process()
    service.running = [running_task("Zerknij", 99), running_task("Inne", 40)]
    assert not restarting(service, []).runs_this_process()
    assert ("get_running_tasks", 1) in service.calls


def test_runs_this_process_false_when_scheduler_fails() -> None:
    service = FakeScheduleService()
    service.running_error = com_error(HRESULT_ACCESS_DENIED)
    assert not restarting(service, []).runs_this_process()


# --- COM on the calling thread (installer plan I6) ---------------------------------------------


def _on_fresh_thread(call: Callable[[], object]) -> object:
    """`call`'s result, or the exception it raised, on a new thread without COM."""
    result: list[object] = []

    def main() -> None:
        try:
            result.append(call())
        except Exception as exc:
            result.append(exc)

    thread = threading.Thread(target=main)
    thread.start()
    thread.join(10)
    return result[0]


def test_a_fresh_thread_has_no_com() -> None:
    """The precondition of the next test: Dispatch on a pool thread fails as it did in the panel."""
    outcome = _on_fresh_thread(lambda: win32com.client.Dispatch("Scripting.Dictionary"))
    if not isinstance(outcome, pywintypes.com_error):
        # A live thread of an earlier test in the multithreaded apartment puts every thread
        # without COM into it implicitly (the full suite); the precondition cannot be shown.
        pytest.skip("another thread holds the multithreaded apartment (implicit MTA)")


def test_connect_initialises_com_on_a_fresh_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """`runs_this_process()` runs in `asyncio.to_thread`; `_connect` must work there."""

    class Scheduler:
        def __init__(self) -> None:
            # a real COM object, so the call fails like `Schedule.Service` without COM
            self.dictionary = real_dispatch("Scripting.Dictionary")

        def Connect(self) -> None:
            pass

    real_dispatch = win32com.client.Dispatch
    monkeypatch.setattr(service_module.win32com.client, "Dispatch", lambda name: Scheduler())
    assert isinstance(_on_fresh_thread(service_module._connect), Scheduler)


def test_connect_keeps_a_thread_in_another_apartment() -> None:
    """The main thread is single-threaded (pythoncom's default); joining again is no error."""

    def call() -> object:
        pythoncom.CoInitialize()  # this thread's apartment: single-threaded
        service_module._ensure_com()
        return win32com.client.Dispatch("Scripting.Dictionary")

    assert not isinstance(_on_fresh_thread(call), Exception)
