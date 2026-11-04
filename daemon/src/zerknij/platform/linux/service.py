"""The daemon's `systemd --user` unit (spec §4.5) and the unit from before the rename (issue #3)."""

import sys

assert sys.platform == "linux"

import asyncio
import os
import shutil
import subprocess
from pathlib import Path

from zerknij.core.checks import Check
from zerknij.platform import paths as platform_paths
from zerknij.platform.service import RestartBy, ServiceError

UNIT_NAME = "zerknij.service"
LEGACY_UNIT = "deskstation.service"
# A hung systemctl must not stop `doctor` from producing a result.
SYSTEMCTL_TIMEOUT_S = 5.0
# Service state for which we suggest logs instead of installation (e.g. a restart loop).
SERVICE_STATES_WITH_LOGS = frozenset({"failed", "activating", "deactivating"})

TEMPLATE = """\
[Unit]
Description=Zerknij daemon
PartOf=graphical-session.target
After=graphical-session.target
# Restarts from the settings panel must not trip the default 5 starts per 10 s.
StartLimitIntervalSec=0

[Service]
ExecStart={exec_start}
Restart=on-failure
RestartSec=3
RestartPreventExitStatus=2
TimeoutStopSec=10

[Install]
WantedBy=graphical-session.target
"""


def render_unit(executable: Path) -> str:
    return TEMPLATE.format(exec_start=f"{executable} run")


class LinuxServiceInstaller:
    def __init__(self, *, systemctl: str = "systemctl") -> None:
        self._systemctl = systemctl

    def unit_path(self) -> Path:
        return platform_paths.user_unit_dir() / UNIT_NAME

    def legacy_unit_path(self) -> Path:
        return platform_paths.user_unit_dir() / LEGACY_UNIT

    def install(self, executable: Path) -> list[str]:
        if not executable.exists():
            raise ServiceError(f"Brak {executable}; uruchom najpierw `uv sync` w katalogu projektu")
        path = self.unit_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render_unit(executable), encoding="utf-8")
        except OSError as exc:
            raise ServiceError(f"Nie można zapisać {path}: {exc.strerror or exc}") from None
        for args in (("daemon-reload",), ("enable", UNIT_NAME), ("restart", UNIT_NAME)):
            self._systemctl_user(*args)
        return [f"Zainstalowano {path} i uruchomiono {UNIT_NAME}"]

    def start(self) -> list[str]:
        if not self.unit_path().exists():
            return []
        self._systemctl_user("start", UNIT_NAME)
        return [f"Uruchomiono {UNIT_NAME}"]

    def stop(self) -> list[str]:
        if not self.unit_path().exists():
            return []
        self._systemctl_user("stop", UNIT_NAME)
        return [f"Zatrzymano {UNIT_NAME}"]

    def uninstall(self) -> list[str]:
        path = self.unit_path()
        if not path.exists():
            return []
        self._systemctl_user("disable", "--now", UNIT_NAME)
        try:
            path.unlink()
        except OSError as exc:
            raise ServiceError(f"Nie można usunąć {path}: {exc.strerror or exc}") from None
        self._systemctl_user("daemon-reload")
        return [f"Usunięto {path} (usługa zatrzymana i wyłączona)"]

    def legacy_installed(self) -> bool:
        return self.legacy_unit_path().exists()

    def legacy_location(self) -> str:
        return str(self.legacy_unit_path())

    def retire_legacy(self) -> list[str]:
        path = self.legacy_unit_path()
        if not path.exists():
            return []
        self._systemctl_user("disable", "--now", LEGACY_UNIT)
        try:
            path.unlink()
        except OSError as exc:
            raise ServiceError(f"Nie można usunąć {path}: {exc.strerror or exc}") from None
        return [f"Usunięto {path} (usługa zatrzymana i wyłączona)"]

    def runs_this_process(self) -> bool:
        command = [self._systemctl, "--user", "show", "--property=MainPID", "--value", UNIT_NAME]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
                timeout=SYSTEMCTL_TIMEOUT_S,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        if result.returncode != 0:
            return False
        try:
            return int(result.stdout.strip()) == os.getpid()
        except ValueError:
            return False

    def restart(self) -> RestartBy:
        # `--no-block`: called from inside the unit, systemd stops this process within
        # milliseconds, so waiting for the job to finish would never return.
        self._systemctl_user("--no-block", "restart", UNIT_NAME)
        return "manager"

    async def diagnose(self) -> list[Check]:
        # In a thread: `systemctl` may take up to its timeout, and the daemon's loop runs this too
        # (the settings panel's status).
        return [await asyncio.to_thread(self._check_service)]

    def _systemctl_user(self, *args: str) -> None:
        command = [self._systemctl, "--user", *args]
        joined = " ".join(command)
        try:
            result = subprocess.run(command, check=False)
        except OSError as exc:
            raise ServiceError(f"Nie można uruchomić `{joined}`: {exc.strerror or exc}") from None
        if result.returncode != 0:
            raise ServiceError(f"`{joined}` zakończyło się kodem {result.returncode}")

    def _check_service(self) -> Check:
        if shutil.which(self._systemctl) is None:
            return Check("check_name.systemd_service", False, "check.systemctl_missing")
        try:
            result = subprocess.run(
                [self._systemctl, "--user", "is-active", UNIT_NAME],
                capture_output=True,
                text=True,
                check=False,
                timeout=SYSTEMCTL_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            return Check(
                "check_name.systemd_service",
                False,
                "check.systemctl_timeout",
                {"seconds": f"{SYSTEMCTL_TIMEOUT_S:g}"},
            )
        state = result.stdout.strip() or "unknown"
        params = {"unit": UNIT_NAME, "state": state}
        # One literal `Check(...)` per hint: `tests/test_check_codes.py` accepts only literal codes,
        # so the hint code cannot be a variable.
        if state in SERVICE_STATES_WITH_LOGS:
            return Check(
                "check_name.systemd_service",
                False,
                "check.service_state",
                params,
                hint_code="check.service_logs_hint",
            )
        if state != "active":
            return Check(
                "check_name.systemd_service",
                False,
                "check.service_state",
                params,
                hint_code="check.service_install_hint",
            )
        return Check("check_name.systemd_service", True, "check.service_state", params)
