"""The `systemd --user` unit, retiring the pre-rename unit and the doctor check (spec §4.4, §4.5)."""

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from zerknij.core.checks import Check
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
    assert await LinuxServiceInstaller().diagnose() == [
        Check("usługa systemd", ok, f"zerknij.service: {state}{hint}")
    ]
    [(command, kwargs)] = calls
    assert command == ["systemctl", "--user", "is-active", "zerknij.service"]
    assert kwargs["timeout"] == linux_service.SYSTEMCTL_TIMEOUT_S


async def test_diagnose_survives_hanging_systemctl(monkeypatch: pytest.MonkeyPatch) -> None:
    def hanging_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", hanging_run)
    assert await LinuxServiceInstaller().diagnose() == [
        Check("usługa systemd", False, "systemctl nie odpowiada w 5 s")
    ]


async def test_diagnose_without_systemctl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("systemctl"))
    assert await LinuxServiceInstaller().diagnose() == [
        Check("usługa systemd", False, "brak systemctl")
    ]
