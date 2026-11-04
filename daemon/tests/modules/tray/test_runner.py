"""The tray runner: follows `health` into the icon and hands menu commands to the desktop shell."""

import asyncio
import dataclasses
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from structlog.testing import capture_logs

from tests.helpers.clock import FakeClock
from zerknij.contracts.desktop import DESKTOP_SHELL, DesktopError
from zerknij.core.db import Database
from zerknij.core.modules import ModuleContext
from zerknij.core.store import StateStore
from zerknij.modules.tray import MODULE
from zerknij.modules.tray.config import TrayConfig
from zerknij.modules.tray.runner import RETRY_S, TrayRunner
from zerknij.modules.tray.view import TrayIcons, tray_state
from zerknij.platform.tray import TrayCommand, TrayError, TrayState
from zerknij.sources.health import DaemonHealth, DisplayUsbHealth, HealthData

ICONS = TrayIcons(ok=Path("/icons/ok.ico"), error=Path("/icons/error.ico"))


class FakeTray:
    def __init__(self, failures: int = 0) -> None:
        self.shown: list[TrayState] = []
        self.runs = 0
        self.cancelled = 0
        self.on_command: Callable[[TrayCommand], None] | None = None
        self._failures = failures
        self.running = asyncio.Event()

    async def run(self, on_command: Callable[[TrayCommand], None]) -> None:
        self.runs += 1
        self.on_command = on_command
        if self.runs <= self._failures:
            raise TrayError("Ikona w zasobniku: OSError")
        self.running.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise

    def show(self, state: TrayState) -> None:
        self.shown.append(state)

    async def host_problem(self) -> str | None:
        return None


class FakeShell:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[str] = []
        self._error = error

    async def open_display(self) -> None:
        self.calls.append("open_display")
        if self._error is not None:
            raise self._error

    async def open_settings(self) -> None:
        self.calls.append("open_settings")
        if self._error is not None:
            raise self._error

    def quit_until_next_login(self) -> None:
        self.calls.append("quit")

    def source_label(self, topic: str) -> str:
        return {"weather": "Pogoda"}.get(topic, topic)


def _store() -> StateStore:
    store = StateStore(Database(None), FakeClock())
    store.register("health")
    store.register("weather")
    return store


def _health(state: str = "searching", port: str | None = None) -> HealthData:
    clock = FakeClock()
    return HealthData(
        daemon=DaemonHealth(version="1.0", started_at=clock.now()),
        session_detection={},
        extensions={},
        display_usb=DisplayUsbHealth(state=state, port=port),  # type: ignore[arg-type]
        sources={},
    )


def _expected(store: StateStore, shell: FakeShell) -> TrayState:
    state = store.get("health")
    assert state is not None
    return tray_state(state.data, label=shell.source_label, icons=ICONS)


def _runner(
    tray: FakeTray, store: StateStore, shell: FakeShell, retry_s: float = RETRY_S
) -> TrayRunner:
    return TrayRunner(tray=tray, store=store, shell=shell, icons=ICONS, retry_s=retry_s)


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_shows_current_health_at_start() -> None:
    store, tray, shell = _store(), FakeTray(), FakeShell()
    store.publish("health", _health("connected", "COM5"))
    runner = _runner(tray, store, shell)
    runner.start()
    try:
        await tray.running.wait()
        assert tray.shown == [_expected(store, shell)]
        assert tray.shown[0].lines == ("Ekran: podłączony (COM5)",)
    finally:
        await runner.stop()


async def test_before_health_shows_starting() -> None:
    store, tray, shell = _store(), FakeTray(), FakeShell()
    runner = _runner(tray, store, shell)
    runner.start()
    try:
        await tray.running.wait()
        assert tray.shown == [TrayState(ICONS.ok, "Zerknij: uruchamianie", ())]
    finally:
        await runner.stop()


async def test_updates_on_health_change_only_when_different() -> None:
    store, tray, shell = _store(), FakeTray(), FakeShell()
    store.publish("health", _health("searching"))
    runner = _runner(tray, store, shell)
    runner.start()
    try:
        await tray.running.wait()
        store.publish("health", _health("connected", "COM5"))
        await _settle()
        assert [s.tooltip for s in tray.shown] == [
            "Zerknij: ekran niepodłączony",
            "Zerknij: ekran podłączony",
        ]
        # New `health` data that the icon does not show (the daemon's version): nothing to show.
        changed = _health("connected", "COM5").model_copy(
            update={"daemon": DaemonHealth(version="2.0", started_at=FakeClock().now())}
        )
        store.publish("health", changed)
        await _settle()
        assert len(tray.shown) == 2
    finally:
        await runner.stop()


async def test_ignores_other_topics() -> None:
    store, tray, shell = _store(), FakeTray(), FakeShell()
    store.publish("health", _health())
    runner = _runner(tray, store, shell)
    runner.start()
    try:
        await tray.running.wait()
        store.publish("weather", _health("connected", "COM9"))
        await _settle()
        assert len(tray.shown) == 1
    finally:
        await runner.stop()


async def test_open_commands_call_shell() -> None:
    store, tray, shell = _store(), FakeTray(), FakeShell()
    runner = _runner(tray, store, shell)
    runner.start()
    try:
        await tray.running.wait()
        assert tray.on_command is not None
        tray.on_command(TrayCommand.OPEN_DISPLAY)
        tray.on_command(TrayCommand.OPEN_SETTINGS)
        await _settle()
        assert shell.calls == ["open_display", "open_settings"]
    finally:
        await runner.stop()


@pytest.mark.parametrize("error", [DesktopError("Brak przeglądarki"), RuntimeError("x")])
async def test_command_error_logged_and_menu_stays(error: Exception) -> None:
    store, tray, shell = _store(), FakeTray(), FakeShell(error)
    store.publish("health", _health())
    runner = _runner(tray, store, shell)
    runner.start()
    try:
        await tray.running.wait()
        assert tray.on_command is not None
        with capture_logs() as logs:
            tray.on_command(TrayCommand.OPEN_SETTINGS)
            await _settle()
        failed = [entry for entry in logs if entry["event"] == "tray_command_failed"]
        assert failed == [
            {
                "event": "tray_command_failed",
                "log_level": "warning",
                "command": "open_settings",
                "error": type(error).__name__,
            }
        ]
        assert tray.runs == 1
        assert tray.cancelled == 0
        assert len(tray.shown) == 1
    finally:
        await runner.stop()


async def test_quit_calls_shell() -> None:
    store, tray, shell = _store(), FakeTray(), FakeShell()
    runner = _runner(tray, store, shell)
    runner.start()
    try:
        await tray.running.wait()
        assert tray.on_command is not None
        tray.on_command(TrayCommand.QUIT)
        assert shell.calls == ["quit"]
    finally:
        await runner.stop()


async def test_tray_error_retried_after_delay() -> None:
    store, tray, shell = _store(), FakeTray(failures=1), FakeShell()
    runner = _runner(tray, store, shell, retry_s=0.05)
    with capture_logs() as logs:
        runner.start()
        try:
            await _settle()
            assert tray.runs == 1
            assert not tray.running.is_set()
            await asyncio.wait_for(tray.running.wait(), timeout=2)
            assert tray.runs == 2
        finally:
            await runner.stop()
    failed = [entry for entry in logs if entry["event"] == "tray_failed"]
    assert failed == [
        {
            "event": "tray_failed",
            "log_level": "warning",
            "error": "TrayError",
            "message": "Ikona w zasobniku: OSError",
        }
    ]


async def test_stop_cancels() -> None:
    store, tray, shell = _store(), FakeTray(), FakeShell()
    store.publish("health", _health())
    runner = _runner(tray, store, shell)
    runner.start()
    await tray.running.wait()
    await runner.stop()
    assert tray.cancelled == 1
    store.publish("health", _health("connected", "COM5"))
    await _settle()
    assert len(tray.shown) == 1
    await runner.stop()  # a second stop is harmless


def _context(services: dict[Any, object], tray: FakeTray) -> ModuleContext[Any, Any]:
    fields: dict[str, Any] = {f.name: None for f in dataclasses.fields(ModuleContext)}
    fields.update(
        config=TrayConfig(),
        store=_store(),
        platform=SimpleNamespace(tray=tray),
        services=services,
    )
    return ModuleContext(**fields)


def test_build_without_shell_has_only_the_check() -> None:
    parts = MODULE.build(_context({}, FakeTray()))
    assert len(parts.checks) == 1
    assert not parts.on_start
    assert not parts.on_stop
    assert parts.sources == ()


def test_build_with_shell_starts_and_stops_a_runner() -> None:
    parts = MODULE.build(_context({DESKTOP_SHELL: FakeShell()}, FakeTray()))
    [start] = parts.on_start
    [stop] = parts.on_stop
    runner = getattr(start, "__self__", None)
    assert isinstance(runner, TrayRunner)
    assert getattr(stop, "__self__", None) is runner
    assert parts.sources == ()
    assert len(parts.checks) == 1
