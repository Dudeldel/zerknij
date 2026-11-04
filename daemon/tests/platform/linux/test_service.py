"""The `systemd --user` unit, retiring the pre-rename unit and the doctor check (spec §4.4, §4.5)."""

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.doctor_lines import lines
from tests.helpers.loop_gap import run_with_loop_gap
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux import service as linux_service
from zerknij.platform.linux.service import UNIT_NAME, LinuxServiceInstaller, render_unit
from zerknij.platform.service import ServiceError

pytestmark = pytest.mark.linux_only


def test_render_unit_ties_service_to_graphical_session() -> None:
    unit = render_unit(Path("/opt/ds/.venv/bin/zerknij"))
    assert "ExecStart=/opt/ds/.venv/bin/zerknij run\n" in unit
    assert "PartOf=graphical-session.target\n" in unit
    assert "WantedBy=graphical-session.target\n" in unit
    assert "Restart=on-failure\n" in unit
    assert "RestartPreventExitStatus=2\n" in unit  # config error without retries


def test_unit_path_honours_xdg_config_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    installer = LinuxServiceInstaller()
    assert installer.unit_path() == tmp_path / "systemd" / "user" / UNIT_NAME
    assert installer.legacy_unit_path() == tmp_path / "systemd" / "user" / "deskstation.service"


def test_linux_platform_has_a_service_installer() -> None:
    assert isinstance(linux_platform().service, LinuxServiceInstaller)


@pytest.fixture
def executable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "venv" / "bin" / "zerknij"
    path.parent.mkdir(parents=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return path


def fake_systemctl(
    monkeypatch: pytest.MonkeyPatch, *, failing: str | None = None
) -> list[list[str]]:
    """Fake `subprocess.run`: records commands, `failing` ends with code 1."""
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 1 if failing in command else 0)

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_install_writes_unit_then_reloads_enables_and_restarts(
    monkeypatch: pytest.MonkeyPatch, executable: Path
) -> None:
    calls = fake_systemctl(monkeypatch)
    installer = LinuxServiceInstaller()
    for _ in range(2):  # second time the same: the command is idempotent
        report = installer.install(executable)
    assert installer.unit_path().read_text(encoding="utf-8") == render_unit(executable)
    assert calls == 2 * [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", UNIT_NAME],
        ["systemctl", "--user", "restart", UNIT_NAME],
    ]
    assert report == [f"Zainstalowano {installer.unit_path()} i uruchomiono {UNIT_NAME}"]


def test_install_uses_the_given_systemctl(
    monkeypatch: pytest.MonkeyPatch, executable: Path
) -> None:
    calls = fake_systemctl(monkeypatch)
    LinuxServiceInstaller(systemctl="/opt/systemctl").install(executable)
    assert [command[0] for command in calls] == 3 * ["/opt/systemctl"]


def test_install_stops_at_first_failing_command(
    monkeypatch: pytest.MonkeyPatch, executable: Path
) -> None:
    calls = fake_systemctl(monkeypatch, failing="enable")
    with pytest.raises(ServiceError) as excinfo:
        LinuxServiceInstaller().install(executable)
    assert calls[-1] == ["systemctl", "--user", "enable", UNIT_NAME]
    assert excinfo.value.message == (
        f"`systemctl --user enable {UNIT_NAME}` zakończyło się kodem 1"
    )


def test_install_without_executable_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    calls = fake_systemctl(monkeypatch)
    installer = LinuxServiceInstaller()
    with pytest.raises(ServiceError) as excinfo:
        installer.install(tmp_path / "brak")
    assert "uruchom najpierw `uv sync`" in excinfo.value.message
    assert (calls, installer.unit_path().exists()) == ([], False)


def test_install_reports_unwritable_unit(monkeypatch: pytest.MonkeyPatch, executable: Path) -> None:
    installer = LinuxServiceInstaller()
    installer.unit_path().mkdir(parents=True)  # a directory in place of the unit file
    calls = fake_systemctl(monkeypatch)
    with pytest.raises(ServiceError) as excinfo:
        installer.install(executable)
    assert f"Nie można zapisać {installer.unit_path()}" in excinfo.value.message
    assert calls == []


def test_install_reports_missing_systemctl(
    monkeypatch: pytest.MonkeyPatch, executable: Path
) -> None:
    def missing(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(2, "No such file or directory", command[0])

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(ServiceError) as excinfo:
        LinuxServiceInstaller().install(executable)
    assert excinfo.value.message == (
        "Nie można uruchomić `systemctl --user daemon-reload`: No such file or directory"
    )


@pytest.fixture
def xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return tmp_path


def make_old_unit(root: Path) -> Path:
    old_unit = root / "config" / "systemd" / "user" / "deskstation.service"
    old_unit.parent.mkdir(parents=True)
    old_unit.write_text("[Unit]\n", encoding="utf-8")
    return old_unit


def make_unit(installer: LinuxServiceInstaller) -> Path:
    path = installer.unit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[Unit]\n", encoding="utf-8")
    return path


def test_start_runs_systemctl_start(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_systemctl(monkeypatch)
    installer = LinuxServiceInstaller()
    unit = make_unit(installer)
    unit_text = unit.read_text(encoding="utf-8")
    assert installer.start() == ["Uruchomiono zerknij.service"]
    assert calls == [["systemctl", "--user", "start", UNIT_NAME]]
    assert unit.read_text(encoding="utf-8") == unit_text  # starting does not rewrite the unit


def test_start_without_unit_is_noop(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("systemctl"))
    assert LinuxServiceInstaller().start() == []


def test_start_failing_command_is_service_error(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_systemctl(monkeypatch, failing="start")
    make_unit(LinuxServiceInstaller())
    with pytest.raises(ServiceError) as excinfo:
        LinuxServiceInstaller().start()
    assert excinfo.value.message == f"`systemctl --user start {UNIT_NAME}` zakończyło się kodem 1"


def test_stop_runs_systemctl_stop(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_systemctl(monkeypatch)
    installer = LinuxServiceInstaller()
    unit = make_unit(installer)
    assert installer.stop() == ["Zatrzymano zerknij.service"]
    assert calls == [["systemctl", "--user", "stop", UNIT_NAME]]
    assert unit.exists()  # stopping keeps the unit


def test_stop_without_unit_is_noop(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("systemctl"))
    assert LinuxServiceInstaller().stop() == []


def test_stop_failing_command_is_service_error(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_systemctl(monkeypatch, failing="stop")
    make_unit(LinuxServiceInstaller())
    with pytest.raises(ServiceError) as excinfo:
        LinuxServiceInstaller().stop()
    assert excinfo.value.message == f"`systemctl --user stop {UNIT_NAME}` zakończyło się kodem 1"


def test_uninstall_disables_and_removes_unit(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_systemctl(monkeypatch)
    installer = LinuxServiceInstaller()
    unit = make_unit(installer)
    report = installer.uninstall()
    assert calls == [
        ["systemctl", "--user", "disable", "--now", UNIT_NAME],
        ["systemctl", "--user", "daemon-reload"],
    ]
    assert not unit.exists()
    assert report == [f"Usunięto {unit} (usługa zatrzymana i wyłączona)"]


def test_uninstall_without_unit_is_noop(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("systemctl"))
    assert LinuxServiceInstaller().uninstall() == []


def test_uninstall_failing_disable_keeps_unit(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_systemctl(monkeypatch, failing="disable")
    installer = LinuxServiceInstaller()
    unit = make_unit(installer)
    with pytest.raises(ServiceError):
        installer.uninstall()
    assert unit.exists()


def test_uninstall_leaves_the_legacy_unit(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_systemctl(monkeypatch)
    old_unit = make_old_unit(xdg)
    installer = LinuxServiceInstaller()
    make_unit(installer)
    installer.uninstall()
    assert old_unit.exists()


def test_retires_old_unit(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_systemctl(monkeypatch)
    old_unit = make_old_unit(xdg)
    installer = LinuxServiceInstaller()
    assert installer.legacy_installed()
    assert installer.legacy_location() == str(old_unit)

    report = installer.retire_legacy()

    assert calls == [["systemctl", "--user", "disable", "--now", "deskstation.service"]]
    assert not old_unit.exists()
    assert not installer.legacy_installed()
    assert report == [f"Usunięto {old_unit} (usługa zatrzymana i wyłączona)"]


def test_no_old_unit_no_systemctl(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("systemctl"))
    installer = LinuxServiceInstaller()
    assert not installer.legacy_installed()
    assert installer.retire_legacy() == []


def test_retire_unit_failing_command_keeps_unit(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda command, **kw: subprocess.CompletedProcess(command, 1)
    )
    old_unit = make_old_unit(xdg)

    with pytest.raises(ServiceError) as excinfo:
        LinuxServiceInstaller().retire_legacy()
    assert old_unit.exists()
    assert excinfo.value.message == (
        "`systemctl --user disable --now deskstation.service` zakończyło się kodem 1"
    )


def test_retire_unit_missing_systemctl_keeps_unit(
    xdg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(subprocess, "run", run)
    old_unit = make_old_unit(xdg)

    with pytest.raises(ServiceError):
        LinuxServiceInstaller().retire_legacy()
    assert old_unit.exists()


@pytest.mark.parametrize(
    ("stdout", "ok", "hint"),
    [
        ("active\n", True, ""),
        ("inactive\n", False, " (instalacja: zerknij install-service)"),
        ("activating\n", False, " (logi: journalctl --user -u zerknij)"),
        ("failed\n", False, " (logi: journalctl --user -u zerknij)"),
    ],
)
async def test_diagnose_reads_is_active(
    monkeypatch: pytest.MonkeyPatch, stdout: str, ok: bool, hint: str
) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0 if ok else 3, stdout=stdout, stderr="")

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", fake_run)
    state = stdout.strip()
    mark = "✔" if ok else "✘"
    assert lines(await LinuxServiceInstaller().diagnose()) == [
        f"{mark} usługa systemd: zerknij.service: {state}{hint}"
    ]
    [(command, kwargs)] = calls
    assert command == ["systemctl", "--user", "is-active", "zerknij.service"]
    assert kwargs["timeout"] == linux_service.SYSTEMCTL_TIMEOUT_S


async def test_diagnose_survives_hanging_systemctl(monkeypatch: pytest.MonkeyPatch) -> None:
    def hanging_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", hanging_run)
    assert lines(await LinuxServiceInstaller().diagnose()) == [
        "✘ usługa systemd: systemctl nie odpowiada w 5 s"
    ]


async def test_diagnose_without_systemctl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("systemctl"))
    assert lines(await LinuxServiceInstaller().diagnose()) == ["✘ usługa systemd: brak systemctl"]


def write_systemctl(tmp_path: Path, body: str) -> Path:
    """A fake `systemctl` script that logs its arguments to `calls` next to it, then runs `body`."""
    script = tmp_path / "fake-bin" / "systemctl"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f'#!/bin/sh\necho "$@" >> "{script.parent}/calls"\n{body}\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def recorded_calls(script: Path) -> list[str]:
    return (script.parent / "calls").read_text(encoding="utf-8").splitlines()


def test_unit_does_not_hit_the_start_limit() -> None:
    # Restarts from the settings panel must not trip the default 5 starts per 10 s.
    unit = render_unit(Path("/opt/ds/.venv/bin/zerknij"))
    section = unit.split("[Unit]\n", 1)[1].split("\n[", 1)[0]
    assert "StartLimitIntervalSec=0\n" in section + "\n"


def test_runs_this_process_compares_main_pid(tmp_path: Path) -> None:
    own = write_systemctl(tmp_path, f"echo {os.getpid()}")
    installer = LinuxServiceInstaller(systemctl=str(own))
    assert installer.runs_this_process() is True
    assert recorded_calls(own) == [f"--user show --property=MainPID --value {UNIT_NAME}"]

    other = write_systemctl(tmp_path / "other", f"echo {os.getpid() + 1}")
    assert LinuxServiceInstaller(systemctl=str(other)).runs_this_process() is False
    stopped = write_systemctl(tmp_path / "stopped", "echo 0")
    assert LinuxServiceInstaller(systemctl=str(stopped)).runs_this_process() is False


@pytest.mark.parametrize(
    "body",
    ["echo failed >&2; exit 1", f"echo {os.getpid()}; exit 3", "echo not-a-pid", "exit 0"],
    ids=["error", "error-with-pid", "garbage", "empty"],
)
def test_runs_this_process_false_on_error_or_timeout(tmp_path: Path, body: str) -> None:
    script = write_systemctl(tmp_path, body)
    assert LinuxServiceInstaller(systemctl=str(script)).runs_this_process() is False


def test_runs_this_process_false_on_timeout_and_missing_systemctl(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(linux_service, "SYSTEMCTL_TIMEOUT_S", 0.2)
    hanging = write_systemctl(tmp_path, "exec sleep 5")
    assert LinuxServiceInstaller(systemctl=str(hanging)).runs_this_process() is False
    missing = LinuxServiceInstaller(systemctl=str(tmp_path / "no-such-systemctl"))
    assert missing.runs_this_process() is False


def test_restart_is_a_no_block_restart_of_the_unit(tmp_path: Path) -> None:
    script = write_systemctl(tmp_path, "exit 0")
    assert LinuxServiceInstaller(systemctl=str(script)).restart() == "manager"
    assert recorded_calls(script) == [f"--user --no-block restart {UNIT_NAME}"]


def test_restart_failure_is_service_error(tmp_path: Path) -> None:
    script = write_systemctl(tmp_path, "exit 3")
    with pytest.raises(ServiceError) as excinfo:
        LinuxServiceInstaller(systemctl=str(script)).restart()
    assert excinfo.value.message == (
        f"`{script} --user --no-block restart {UNIT_NAME}` zakończyło się kodem 3"
    )
    missing = LinuxServiceInstaller(systemctl=str(tmp_path / "no-such-systemctl"))
    with pytest.raises(ServiceError) as excinfo:
        missing.restart()
    assert excinfo.value.message.startswith("Nie można uruchomić `")


async def test_diagnose_does_not_block_the_loop(tmp_path: Path) -> None:
    slow = write_systemctl(tmp_path, "sleep 0.6; echo active")
    checks, gap = await run_with_loop_gap(LinuxServiceInstaller(systemctl=str(slow)).diagnose())
    assert [check.params.get("state") for check in checks] == ["active"]
    assert gap < 0.3
