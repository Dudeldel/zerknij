import sys
from pathlib import Path

import pytest

from zerknij.service_unit import daemon_executable


def test_daemon_executable_comes_from_running_venv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Path from `sys.prefix`, so it does not depend on the directory the command is run from."""
    monkeypatch.setattr(sys, "prefix", "/opt/ds/.venv")
    assert daemon_executable() == Path("/opt/ds/.venv/bin/zerknij")
