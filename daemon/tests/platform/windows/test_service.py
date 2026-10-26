"""The Task Scheduler service installer (`WindowsServiceInstaller`) on a fake `Schedule.Service`."""

import asyncio
from pathlib import Path

import pytest

from tests.helpers.fake_task_scheduler import (
    HRESULT_ACCESS_DENIED,
    FakeScheduleService,
    com_error,
    dispatch_error,
)
from zerknij.core.checks import Check
from zerknij.platform.service import ServiceError, ServiceInstaller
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
    assert action.Arguments == "-X utf8 -m zerknij run"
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


def diagnose(service: FakeScheduleService) -> list[Check]:
    return asyncio.run(make(service).diagnose())


def test_diagnose_running() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij", state=service_logic.TASK_STATE_RUNNING, last_result=0x41301)
    assert diagnose(service) == [Check(CHECK_NAME, True, "zadanie Zerknij: działa")]
    # A read only: nothing is registered, run or stopped.
    assert names(service).count("register") == 0
    assert "run" not in names(service)
    assert "stop" not in names(service)


def test_diagnose_stopped_task_shows_state_and_last_result() -> None:
    service = FakeScheduleService()
    service.add_task("Zerknij", state=3, last_result=2)
    assert diagnose(service) == [
        Check(CHECK_NAME, False, "zadanie Zerknij: gotowe, ostatni wynik 0x00000002")
    ]
    service.add_task("Zerknij", state=1, last_result=0)
    assert diagnose(service) == [
        Check(
            CHECK_NAME,
            False,
            f"zadanie Zerknij: wyłączone, ostatni wynik 0x00000000 {INSTALL_HINT}",
        )
    ]


def test_diagnose_missing_task() -> None:
    assert diagnose(FakeScheduleService()) == [
        Check(CHECK_NAME, False, f"brak zadania Zerknij {INSTALL_HINT}")
    ]


def test_diagnose_scheduler_unavailable() -> None:
    def refuse() -> FakeScheduleService:
        raise com_error(-2147221005)

    installer = WindowsServiceInstaller(connect=refuse, user=lambda: USER)
    assert asyncio.run(installer.diagnose()) == [
        Check(CHECK_NAME, False, "Harmonogram zadań niedostępny (0x800401f3)")
    ]
    # Any other failure of the task read is "unavailable" too, with its code.
    service = FakeScheduleService()
    service.get_task_error = dispatch_error(HRESULT_ACCESS_DENIED)
    assert diagnose(service) == [
        Check(CHECK_NAME, False, "Harmonogram zadań niedostępny (0x80070005)")
    ]


def test_no_legacy_on_windows() -> None:
    installer: ServiceInstaller = make(FakeScheduleService())
    assert installer.legacy_installed() is False
    assert installer.legacy_location() == ""
    assert installer.retire_legacy() == []
