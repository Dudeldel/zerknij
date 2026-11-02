import sys
from pathlib import Path

import pytest

from zerknij.service_unit import daemon_executable


@pytest.mark.linux_only
def test_daemon_executable_comes_from_running_venv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Path from `sys.prefix`, so it does not depend on the directory the command is run from."""
    monkeypatch.setattr(sys, "prefix", "/opt/ds/.venv")
    assert daemon_executable() == Path("/opt/ds/.venv/bin/zerknij")


@pytest.mark.windows_only
def test_windows_daemon_executable_is_pythonw_of_the_running_venv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    venv = tmp_path / ".venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text("", encoding="utf-8")  # a venv, not an installed bundle
    monkeypatch.setattr(sys, "prefix", str(venv))
    assert daemon_executable() == venv / "Scripts" / "pythonw.exe"
