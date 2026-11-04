"""`doctor` line of the tray module: always ok, the detail says what the host check found."""

from collections.abc import Callable

from tests.helpers.doctor_lines import line, lines
from zerknij.modules.tray.checks import check_tray_host, tray_checks
from zerknij.platform.tray import TrayCommand, TrayState

NO_WATCHER = "brak StatusNotifierWatcher (rozszerzenie AppIndicator wyłączone?)"


class HostTray:
    def __init__(self, problem: str | None) -> None:
        self._problem = problem

    async def run(self, on_command: Callable[[TrayCommand], None]) -> None:
        raise NotImplementedError

    def show(self, state: TrayState) -> None:
        raise NotImplementedError

    async def host_problem(self) -> str | None:
        return self._problem


async def test_check_without_problem() -> None:
    assert line(await check_tray_host(HostTray(None))) == (
        "✔ zasobnik: ikona w obszarze powiadomień"
    )


async def test_check_with_problem() -> None:
    check = await check_tray_host(HostTray(NO_WATCHER))
    assert check.ok
    assert line(check) == f"✔ zasobnik: {NO_WATCHER}"


async def test_module_check_runs_the_host_check() -> None:
    [check] = tray_checks(HostTray(NO_WATCHER))
    assert lines(await check()) == [f"✔ zasobnik: {NO_WATCHER}"]
