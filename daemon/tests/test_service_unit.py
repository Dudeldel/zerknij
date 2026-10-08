import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from deskstation import service_unit
from deskstation.service_unit import (
    UNIT_NAME,
    daemon_executable,
    install_service,
    render_unit,
    unit_path,
)


def test_render_unit_ties_service_to_graphical_session() -> None:
    unit = render_unit(Path("/opt/ds/.venv/bin/deskstation"))
    assert "ExecStart=/opt/ds/.venv/bin/deskstation run\n" in unit
    assert "PartOf=graphical-session.target\n" in unit
    assert "WantedBy=graphical-session.target\n" in unit
    assert "Restart=on-failure\n" in unit
    assert "RestartPreventExitStatus=2\n" in unit  # błąd configu bez ponawiania


def test_unit_path_honours_xdg_config_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert unit_path() == tmp_path / "systemd" / "user" / UNIT_NAME


def test_daemon_executable_comes_from_running_venv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ścieżka z `sys.prefix`, więc nie zależy od katalogu, z którego wywołano polecenie."""
    monkeypatch.setattr(sys, "prefix", "/opt/ds/.venv")
    assert daemon_executable() == Path("/opt/ds/.venv/bin/deskstation")


@pytest.fixture
def executable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "venv" / "bin" / "deskstation"
    path.parent.mkdir(parents=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(service_unit, "daemon_executable", lambda: path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return path


def fake_systemctl(
    monkeypatch: pytest.MonkeyPatch, *, failing: str | None = None
) -> list[list[str]]:
    """Atrapa `subprocess.run`: zapisuje polecenia, `failing` kończy się kodem 1."""
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 1 if failing in command else 0)

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_install_service_writes_unit_then_reloads_enables_and_restarts(
    monkeypatch: pytest.MonkeyPatch, executable: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_systemctl(monkeypatch)
    for _ in range(2):  # drugi raz to samo: polecenie jest idempotentne
        assert install_service() == 0
    assert unit_path().read_text(encoding="utf-8") == render_unit(executable)
    assert calls == 2 * [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", UNIT_NAME],
        ["systemctl", "--user", "restart", UNIT_NAME],
    ]
    assert f"Zainstalowano {unit_path()} i uruchomiono {UNIT_NAME}" in capsys.readouterr().out


def test_install_service_stops_at_first_failing_command(
    monkeypatch: pytest.MonkeyPatch, executable: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_systemctl(monkeypatch, failing="enable")
    assert install_service() == 1
    assert calls[-1] == ["systemctl", "--user", "enable", UNIT_NAME]
    err = capsys.readouterr().err
    assert f"`systemctl --user enable {UNIT_NAME}` zakończyło się kodem 1" in err


def test_install_service_without_executable_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(service_unit, "daemon_executable", lambda: tmp_path / "brak")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    calls = fake_systemctl(monkeypatch)
    assert install_service() == 1
    assert "uruchom najpierw `uv sync`" in capsys.readouterr().err
    assert (calls, unit_path().exists()) == ([], False)


def test_install_service_reports_unwritable_unit(
    monkeypatch: pytest.MonkeyPatch, executable: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    unit_path().mkdir(parents=True)  # katalog w miejscu pliku unitu
    calls = fake_systemctl(monkeypatch)
    assert install_service() == 1
    assert f"Nie można zapisać {unit_path()}" in capsys.readouterr().err
    assert calls == []


def test_install_service_reports_missing_systemctl(
    monkeypatch: pytest.MonkeyPatch, executable: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def missing(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(2, "No such file or directory", command[0])

    monkeypatch.setattr(subprocess, "run", missing)
    assert install_service() == 1
    err = capsys.readouterr().err
    assert "Nie można uruchomić `systemctl --user daemon-reload`: No such file or directory" in err
