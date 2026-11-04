"""A `ServiceInstaller` for tests that only cares about restarts."""

from pathlib import Path

from zerknij.core.checks import Check
from zerknij.platform.service import RestartBy, ServiceError


class FakeServiceInstaller:
    """Records `restart()` calls; the other methods do nothing."""

    def __init__(
        self,
        *,
        runs: bool = True,
        restart_by: RestartBy = "manager",
        error: ServiceError | None = None,
    ) -> None:
        self.runs = runs
        self.restart_by: RestartBy = restart_by
        self.error = error
        self.restarts = 0

    def install(self, executable: Path) -> list[str]:
        return []

    def start(self) -> list[str]:
        return []

    def stop(self) -> list[str]:
        return []

    def uninstall(self) -> list[str]:
        return []

    def legacy_installed(self) -> bool:
        return False

    def legacy_location(self) -> str:
        return ""

    def retire_legacy(self) -> list[str]:
        return []

    def runs_this_process(self) -> bool:
        return self.runs

    def restart(self) -> RestartBy:
        self.restarts += 1
        if self.error is not None:
            raise self.error
        return self.restart_by

    async def diagnose(self) -> list[Check]:
        return []
