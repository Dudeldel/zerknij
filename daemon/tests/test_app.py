"""The whole daemon: API + session on a private bus, lock, stop, state restore."""

import asyncio
import json
import signal
import socket
import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx
import structlog

from tests.helpers.config import make_config
from tests.helpers.fake_dbus import UID, export_desktop
from tests.helpers.platform import fake_platform
from tests.helpers.sample_modules import sample_module
from tests.helpers.texts import pl
from tests.helpers.wait import wait_until
from tests.modules.weather.test_source import forecast
from zerknij import app, quit_marker
from zerknij.app import SHUTDOWN_TIMEOUT_S, Daemon, StartupError, run_daemon
from zerknij.config import (
    ApiConfig,
    DisplayUsbConfig,
    known_sections,
)
from zerknij.contracts.browser import URL_OPENER
from zerknij.contracts.desktop import DESKTOP_SHELL
from zerknij.core.clock import Clock, SystemClock
from zerknij.core.db import Database
from zerknij.core.http import make_http_client
from zerknij.core.modules import Module, ModuleContext, ModuleParts, ServiceKey
from zerknij.core.privacy import is_active
from zerknij.core.topics import TopicStatus
from zerknij.core.views import view_topic
from zerknij.desktop_shell import DaemonDesktopShell
from zerknij.hubs.base import ExtensionHub
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.browser.config import BROWSER_SECTION, BrowserConfig
from zerknij.modules.browser.hub import ExtensionUrlOpener
from zerknij.modules.claude.config import ClaudeConfig
from zerknij.modules.claude.usage import USAGE_URL
from zerknij.modules.weather.client import FORECAST_URL
from zerknij.modules.weather.config import WeatherConfig
from zerknij.platform import Platform
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux.session_lock import LinuxSessionLock
from zerknij.secrets import Secrets

pytestmark = pytest.mark.linux_only

TOKEN = "d" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WEATHER = WeatherConfig(latitude=52.23, longitude=21.01)
NO_BUS = "unix:path=/nonexistent/zerknij-test-bus"  # the session source never touches it anyway
# Fake ccusage: the default `claude.ccusage_command` is nvm paths under the home directory,
# and the real ccusage does not start in tests.
FAKE_CCUSAGE = "#!/bin/sh\necho '{\"daily\": []}'\n"


def fake_claude() -> ClaudeConfig:
    script = Path.home() / "ccusage-fake"  # HOME from the autouse `isolated_home`, in tmp_path
    if not script.exists():
        script.write_text(FAKE_CCUSAGE)
        script.chmod(0o700)
    return ClaudeConfig(ccusage_command=[str(script)])


class RecordingFactory:
    """Factory of HTTP clients that remembers what it issued (real clients, nothing connects)."""

    def __init__(self) -> None:
        self.clients: list[httpx.AsyncClient] = []

    def __call__(self) -> httpx.AsyncClient:
        client = make_http_client()
        self.clients.append(client)
        return client


def make_daemon(
    private_bus: str,
    db_path: Path,
    *,
    listen: str = "127.0.0.1:0",
    weather: WeatherConfig | dict[str, Any] | None = None,
    http_factory: Callable[[], httpx.AsyncClient] = make_http_client,
    secrets: Secrets | None = None,
    extension_hubs: Sequence[ExtensionHub] = (),
    clock: Clock | None = None,
    platform: Platform | None = None,
    modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES,
    state_dir: Path | None = None,
    request_stop: Callable[[], None] | None = None,
    request_restart: Callable[[], None] | None = None,
    **sections: Any,
) -> Daemon:
    # `sections`: any other Config fields passed by name, e.g. browser=BrowserConfig(...); a
    # module's section by its id, e.g. sample={...}.
    sections.setdefault("claude", fake_claude())
    known = known_sections()
    config = make_config(
        sections=known + tuple(m.section for m in modules if m.section not in known),
        api=ApiConfig(listen=listen),
        weather=weather,
        **sections,
    )
    clock = clock or SystemClock()
    return Daemon(
        config,
        token=TOKEN,
        db_path=db_path,
        secrets=secrets,
        clock=clock,
        http_factory=http_factory,
        extension_hubs=extension_hubs,
        modules=modules,
        platform=platform if platform is not None else private_bus_platform(private_bus),
        state_dir=state_dir,
        request_stop=request_stop,
        request_restart=request_restart,
    )


def topic_order(modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES) -> list[str]:
    """Topic order of `hello` and snapshots: the core's `session` and `clock`, then each module's
    topics in registry and manifest order (built or disabled), then their views in the same order
    (`view.<topic>.<shape>`), `layout`, `health` last.
    """
    topics = [topic for m in modules for topic in m.topics]
    views = [view_topic(topic.name, shape) for topic in topics for shape in topic.views]
    return ["session", "clock", *(topic.name for topic in topics), *views, "layout", "health"]


def private_bus_platform(private_bus: str, **overrides: Any) -> Platform:
    """The Linux platform on the private bus, with lock detection polling every 0.2 s.

    `overrides` replace further capabilities by field name (as in `linux_platform`).
    """
    lock = LinuxSessionLock(
        uid=UID, system_bus_address=private_bus, session_bus_address=private_bus, poll_s=0.2
    )
    return linux_platform(
        uid=UID,
        system_bus_address=private_bus,
        session_bus_address=private_bus,
        **({"session_lock": lock} | overrides),
    )


async def receive_until(
    ws: aiohttp.ClientWebSocketResponse, predicate: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    while True:
        message: dict[str, Any] = await ws.receive_json(timeout=3)
        if predicate(message):
            return message


def session_active(daemon: Daemon) -> bool:
    """The session state the macros check before every step (spec §10.1, decision 2)."""
    return is_active(daemon.store.get("session"))


def status(daemon: Daemon, topic: str) -> TopicStatus | None:
    state = daemon.store.get(topic)
    return None if state is None else state.status


def snapshot_with_session(state: str) -> Callable[[dict[str, Any]], bool]:
    def predicate(message: dict[str, Any]) -> bool:
        if message["type"] != "snapshot":
            return False
        data = message["topics"]["session"]["data"]
        return data is not None and data["state"] == state

    return predicate


async def test_daemon_end_to_end(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    stopped = False
    try:
        url = f"http://127.0.0.1:{daemon.server.bound_port}/api/v1/ws"
        async with (
            aiohttp.ClientSession(headers={"Authorization": f"Bearer {TOKEN}"}) as http,
            http.ws_connect(url) as ws,
        ):
            hello = await ws.receive_json(timeout=3)
            assert hello["topics"] == topic_order()
            await receive_until(ws, snapshot_with_session("active"))
            desktop.session.set_locked(True)
            locked = await receive_until(ws, snapshot_with_session("locked"))
            assert locked["topics"]["weather"]["status"] == "disabled"
            desktop.session.set_locked(False)
            await receive_until(ws, snapshot_with_session("active"))
            await daemon.stop()
            stopped = True
            await receive_until(ws, snapshot_with_session("logging_out"))
            closing = await ws.receive(timeout=3)
            assert closing.type == aiohttp.WSMsgType.CLOSE
            assert closing.data == 4001
    finally:
        if not stopped:
            await daemon.stop()
        desktop.bus.disconnect()


def claude_finished(message: dict[str, Any]) -> bool:
    return message["type"] == "event" and message["kind"] == "claude.finished"


def claude_sessions_topic(message: dict[str, Any]) -> bool:
    return message["type"] == "topic" and message["name"] == "claude_sessions"


async def post_hook(http: aiohttp.ClientSession, base: str, event: str, cwd: Path) -> None:
    body = {
        "session_id": "s1",
        "transcript_path": "/home/u/.claude/projects/x/s1.jsonl",
        "cwd": str(cwd),
        "permission_mode": "default",
        "hook_event_name": event,
        "prompt": "treść promptu",
    }
    async with http.post(f"{base}/hooks/claude", json=body) as response:
        assert response.status == 204


async def test_claude_hooks_reach_ws_client_through_the_privacy_gate(
    private_bus: str, tmp_path: Path
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    project = tmp_path / "projekt"
    (project / ".git").mkdir(parents=True)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    loop = asyncio.get_running_loop()
    try:
        base = f"http://127.0.0.1:{daemon.server.bound_port}"
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{base}/api/v1/ws") as ws,
        ):
            hello = await ws.receive_json(timeout=3)
            assert {"claude_sessions", "claude_usage"} <= set(hello["topics"])
            assert hello["topics"][-1] == "health"
            await receive_until(ws, snapshot_with_session("active"))
            await post_hook(http, base, "UserPromptSubmit", project)
            sent = loop.time()
            await post_hook(http, base, "Stop", project)
            finished = await receive_until(ws, claude_finished)
            assert loop.time() - sent <= 1.0
            assert finished["data"] == {"session_id": "s1", "project": "projekt"}

            desktop.session.set_locked(True)
            await receive_until(ws, snapshot_with_session("locked"))
            await post_hook(http, base, "UserPromptSubmit", project)
            await post_hook(http, base, "Stop", project)
            # The topic goes before the event (`handle_hook` publishes, then emits).
            topics: list[dict[str, Any]] = []

            def topic_then_finished(message: dict[str, Any]) -> bool:
                if claude_sessions_topic(message):
                    topics.append(message["state"])
                return claude_finished(message)

            finished = await receive_until(ws, topic_then_finished)
            assert finished["data"] == {}
            assert topics[-1]["status"] == "redacted"
            assert topics[-1]["data"] == {"count": 1}
    finally:
        await daemon.stop()
        desktop.bus.disconnect()
    assert [source.topic for source in daemon.module("claude").sources] == [
        "claude_sessions",
        "claude_usage",
    ]


async def test_daemon_publishes_claude_usage_from_its_own_client(
    private_bus: str, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    await export_desktop(private_bus)
    credentials = tmp_path / ".credentials.json"
    oauth = {"accessToken": "sk-ant-oat01-SYNTETYCZNY-0000", "expiresAt": 4102444800000}
    credentials.write_text(json.dumps({"claudeAiOauth": oauth}), encoding="utf-8")
    usage = json.loads(
        (Path(__file__).parent / "fixtures" / "claude_usage.json").read_text(encoding="utf-8")
    )
    route = respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage))
    factory = RecordingFactory()
    claude = fake_claude().model_copy(update={"credentials_file": credentials})
    daemon = make_daemon(private_bus, tmp_path / "state.db", http_factory=factory, claude=claude)
    await daemon.start()
    try:
        await wait_until(lambda: status(daemon, "claude_usage") == TopicStatus.OK, timeout=3)
    finally:
        await daemon.stop()
    state = daemon.store.get("claude_usage")
    assert state is not None and state.data is not None
    assert state.data["session_5h"]["used_pct"] == 23.0
    assert state.data["weekly"]["used_pct"] == 42.0
    zero = {"tokens": 0, "cost_usd": 0.0}
    assert state.data["stats"] == {"today": zero, "month": zero}
    assert route.call_count == 1
    assert factory.clients[0].is_closed


async def test_restart_restores_last_good_state(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    first = make_daemon(private_bus, tmp_path / "state.db")
    await first.start()
    await wait_until(lambda: status(first, "clock") == TopicStatus.OK, timeout=3)
    await first.stop()
    second = make_daemon(private_bus, tmp_path / "state.db")
    second.store.restore()
    restored = second.store.get("clock")
    assert restored is not None
    assert restored.status == TopicStatus.STALE
    assert restored.data is not None and "weekday" in restored.data
    second.db.close()
    desktop.bus.disconnect()


def corrupt_copies(directory: Path) -> list[bytes]:
    return [path.read_bytes() for path in directory.glob("state.db.corrupt-*")]


async def test_corrupt_state_db_does_not_stop_daemon(private_bus: str, tmp_path: Path) -> None:
    await export_desktop(private_bus)
    garbage = b"to nie jest baza SQLite " * 100
    path = tmp_path / "state.db"
    path.write_bytes(garbage)
    daemon = make_daemon(private_bus, path)
    await daemon.start()
    try:
        await wait_until(daemon.hub.active, timeout=3)
    finally:
        await daemon.stop()
    assert corrupt_copies(tmp_path) == [garbage]


async def test_busy_port_is_readable_startup_error_without_leaks(tmp_path: Path) -> None:
    factory = RecordingFactory()
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        listen = f"127.0.0.1:{busy.getsockname()[1]}"
        daemon = make_daemon(
            NO_BUS, tmp_path / "state.db", listen=listen, weather=WEATHER, http_factory=factory
        )
        daemon.new_http_client()
        with pytest.raises(StartupError, match=f"Nie można uruchomić API na {listen}: "):
            await daemon.start()
    assert daemon.server._runner.server is None
    assert len(factory.clients) == 4  # weather, Claude limits, cover art and an extra one
    assert all(client.is_closed for client in factory.clients)
    with pytest.raises(sqlite3.ProgrammingError):
        daemon.db.load_topics()


async def test_opener_runs_configured_chrome_command_through_the_daemon_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(
        api=ApiConfig(listen="127.0.0.1:0"),
        browser=BrowserConfig(chrome_command=["my-chrome", "--incognito"]),
        claude=fake_claude(),
    )
    daemon = Daemon(config, token=TOKEN, db_path=tmp_path / "state.db")
    launched: list[list[str]] = []

    async def record(argv: Sequence[str]) -> None:
        launched.append(list(argv))

    monkeypatch.setattr(daemon.platform.launcher, "launch", record)
    try:
        opener = daemon.services[URL_OPENER]
        assert isinstance(opener, ExtensionUrlOpener)
        await opener.open("https://example.com/a")
    finally:
        daemon.db.close()
    assert launched == [["my-chrome", "--incognito", "https://example.com/a"]]


def test_daemon_provides_desktop_shell_to_modules_that_ask(tmp_path: Path) -> None:
    received: dict[str, dict[ServiceKey[Any], object]] = {}

    def recording(module_id: str) -> Callable[[ModuleContext[Any, Any]], ModuleParts]:
        def build(ctx: ModuleContext[Any, Any]) -> ModuleParts:
            received[module_id] = dict(ctx.services)
            return ModuleParts()

        return build

    modules = [
        sample_module("asks", build=recording("asks"), optional_requires=[DESKTOP_SHELL]),
        sample_module("plain", build=recording("plain")),
    ]
    stops: list[str] = []
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        modules=modules,
        state_dir=tmp_path / "state",
        request_stop=lambda: stops.append("stop"),
        asks={},
        plain={},
    )
    try:
        shell = received["asks"][DESKTOP_SHELL]
        assert shell is daemon.desktop_shell
        assert isinstance(shell, DaemonDesktopShell)
        assert received["plain"] == {}
        assert shell.source_label("session") == "Sesja"
        shell.quit_until_next_login()  # no login on Linux: no marker, only the stop
        assert stops == ["stop"]
        assert not quit_marker.exists(tmp_path / "state")
    finally:
        daemon.db.close()


def test_make_daemon_passes_extra_sections_to_config(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", browser=BrowserConfig(chrome_command=["x"]))
    try:
        browser = daemon.config.section(BROWSER_SECTION)
        assert browser is not None and browser.chrome_command == ["x"]
    finally:
        daemon.db.close()


@pytest.mark.parametrize(
    "sections",
    [{}, {"weather": WEATHER, "discord": {}}],
    ids=["defaults", "weather-and-discord"],
)
def test_topics_are_registered_in_registry_order_whatever_is_enabled(
    tmp_path: Path, sections: dict[str, Any]
) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **sections)
    try:
        names = daemon.store.names()
        weather, view = daemon.store.get("weather"), daemon.store.get("view.weather.value")
    finally:
        daemon.db.close()
    assert names == topic_order()
    assert "view.weather.value" in names
    # A view mirrors its source: disabled with the source's reason, or not read yet.
    assert weather is not None and view is not None
    assert (view.status, view.error) == (weather.status, weather.error)


def test_unusable_state_db_path_is_startup_error(tmp_path: Path) -> None:
    (tmp_path / "plik").write_text("nie katalog")
    with pytest.raises(StartupError, match="Nie można otworzyć bazy stanu"):
        make_daemon(NO_BUS, tmp_path / "plik" / "state.db")


def test_platform_without_lock_detection_is_startup_error(tmp_path: Path) -> None:
    """Privacy depends on lock detection, so the daemon does not start without it."""
    config = make_config(api=ApiConfig(listen="127.0.0.1:0"), claude=fake_claude())
    db_path = tmp_path / "state.db"
    with pytest.raises(StartupError, match="Brak wykrywania blokady na tej platformie"):
        Daemon(config, token=TOKEN, db_path=db_path, platform=fake_platform())
    assert not db_path.exists()


def test_platform_without_app_launcher_disables_its_modules_and_the_daemon_starts(
    tmp_path: Path,
) -> None:
    config = make_config(
        api=ApiConfig(listen="127.0.0.1:0"),
        claude=fake_claude(),
        discord={},
        display_usb={"enabled": False},
    )
    platform = fake_platform(session_lock=object(), notifications=object())
    daemon = Daemon(config, token=TOKEN, db_path=tmp_path / "state.db", platform=platform)
    try:
        disabled = {d.module.id: pl(d.reason) for d in daemon.resolution.disabled}
        assert disabled["browser"] == "Wymaga AppLauncher, niedostępne na tej platformie"
        assert disabled["discord"] == "Wymaga AppLauncher, niedostępne na tej platformie"
        # The macros run without it: a `launch` step has no executor ("krok niedostępny").
        assert "macros" in [m.id for m in daemon.resolution.enabled]
        assert "macro.run" in daemon.registry.names()
    finally:
        daemon.db.close()


def test_platform_without_system_stats_disables_the_topic_and_the_daemon_starts(
    tmp_path: Path,
) -> None:
    config = make_config(
        api=ApiConfig(listen="127.0.0.1:0"),
        claude=fake_claude(),
        display_usb=DisplayUsbConfig(enabled=False),
    )
    platform = fake_platform(
        session_lock=object(), media=object(), microphone=object(), launcher=object()
    )
    daemon = Daemon(config, token=TOKEN, db_path=tmp_path / "state.db", platform=platform)
    try:
        state = daemon.store.get("system")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == "Wymaga SystemStats, niedostępne na tej platformie"
        assert daemon.store.is_volatile("system")
    finally:
        daemon.db.close()


def test_platform_without_serial_ports_is_startup_error_with_display_usb(tmp_path: Path) -> None:
    config = make_config(api=ApiConfig(listen="127.0.0.1:0"), claude=fake_claude())
    db_path = tmp_path / "state.db"
    platform = fake_platform(
        session_lock=object(),
        media=object(),
        microphone=object(),
        launcher=object(),
        stats=object(),
    )
    assert config.display_usb.enabled
    with pytest.raises(StartupError, match="Brak SerialPorts na tej platformie"):
        Daemon(config, token=TOKEN, db_path=db_path, platform=platform)
    assert not db_path.exists()


def test_platform_without_serial_ports_is_fine_without_display_usb(
    private_bus: str, tmp_path: Path
) -> None:
    platform = private_bus_platform(private_bus, serial=None)
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        display_usb=DisplayUsbConfig(enabled=False),
        platform=platform,
    )
    assert daemon.usb_link is None


def test_platform_without_notification_monitor_is_fine_without_discord(
    private_bus: str, tmp_path: Path
) -> None:
    platform = private_bus_platform(private_bus, notifications=None)
    daemon = make_daemon(private_bus, tmp_path / "state.db", platform=platform)
    try:
        state = daemon.store.get("discord")
        assert state is not None and state.status == TopicStatus.DISABLED
    finally:
        daemon.db.close()


async def test_second_start_is_refused(private_bus: str, tmp_path: Path) -> None:
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    try:
        with pytest.raises(RuntimeError, match="tylko raz"):
            await daemon.start()
        url = f"http://127.0.0.1:{daemon.server.bound_port}/api/v1/state"
        async with aiohttp.ClientSession(headers=AUTH) as http, http.get(url) as response:
            assert response.status == 200
    finally:
        await daemon.stop()


async def test_new_http_client_gives_separate_clients_closed_by_stop(
    private_bus: str, tmp_path: Path
) -> None:
    await export_desktop(private_bus)
    factory = RecordingFactory()
    daemon = make_daemon(private_bus, tmp_path / "state.db", http_factory=factory)
    first = daemon.new_http_client()
    second = daemon.new_http_client()
    assert first is not second
    assert factory.clients[-2:] == [first, second]  # Claude and cover art earlier
    await daemon.start()
    assert not first.is_closed and not second.is_closed
    await daemon.stop()
    assert first.is_closed and second.is_closed


async def test_new_http_client_forgets_closed_clients(private_bus: str, tmp_path: Path) -> None:
    # A client made for one check and closed by it is not kept until the daemon stops.
    daemon = make_daemon(private_bus, tmp_path / "state.db", http_factory=RecordingFactory())
    try:
        once = daemon.new_http_client()
        await once.aclose()
        kept = daemon.new_http_client()
        assert once not in daemon._http_clients
        assert kept in daemon._http_clients
    finally:
        await daemon.stop()
    assert kept.is_closed


async def test_weather_gets_its_own_client_closed_by_stop(
    private_bus: str, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    await export_desktop(private_bus)
    respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    factory = RecordingFactory()
    daemon = make_daemon(private_bus, tmp_path / "state.db", weather=WEATHER, http_factory=factory)
    assert len(factory.clients) == 3  # weather, Claude limits and cover art
    await daemon.start()
    try:
        await wait_until(lambda: status(daemon, "weather") == TopicStatus.OK, timeout=3)
    finally:
        await daemon.stop()
    assert all(client.is_closed for client in factory.clients)


async def test_without_weather_section_factory_makes_clients_for_claude_limits_and_art(
    private_bus: str, tmp_path: Path
) -> None:
    await export_desktop(private_bus)
    factory = RecordingFactory()
    daemon = make_daemon(private_bus, tmp_path / "state.db", http_factory=factory)
    assert len(factory.clients) == 2  # Claude limits and cover art
    await daemon.start()
    await daemon.stop()
    assert len(factory.clients) == 2
    assert all(client.is_closed for client in factory.clients)


async def test_failing_client_close_does_not_stop_the_others_or_sqlite(
    tmp_path: Path,
) -> None:
    factory = RecordingFactory()
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", http_factory=factory)
    broken = daemon.new_http_client()
    healthy = daemon.new_http_client()

    real_aclose = broken.aclose

    async def failing_aclose() -> None:
        await real_aclose()  # the real client closes, but the call ends with an error
        raise RuntimeError("close failed")

    broken.aclose = failing_aclose  # type: ignore[method-assign]
    with structlog.testing.capture_logs() as logs:
        await daemon._release()
    assert healthy.is_closed
    with pytest.raises(sqlite3.ProgrammingError):
        daemon.db.load_topics()
    failures = [entry for entry in logs if entry["event"] == "http_client_close_failed"]
    assert len(failures) == 1


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
async def test_run_daemon_stops_gracefully_on_signal(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, signum: signal.Signals
) -> None:
    await export_desktop(private_bus)
    daemons: list[Daemon] = []

    class RecordedDaemon(Daemon):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            daemons.append(self)

    monkeypatch.setattr(app, "current_platform", lambda: private_bus_platform(private_bus))
    monkeypatch.setattr(app, "Daemon", RecordedDaemon)
    config = make_config(api=ApiConfig(listen="127.0.0.1:0"), claude=fake_claude())
    db_path = tmp_path / "state.db"
    task = asyncio.create_task(
        run_daemon(
            config, token=TOKEN, secrets=Secrets(), db_path=db_path, state_dir=tmp_path / "state"
        )
    )
    try:
        # `active` only after the sources start, and signal handling is set up before the start.
        await wait_until(lambda: bool(daemons) and daemons[0].hub.active(), timeout=3)
        url = f"http://127.0.0.1:{daemons[0].server.bound_port}/api/v1/ws"
        async with aiohttp.ClientSession(headers=AUTH) as http, http.ws_connect(url) as ws:
            await receive_until(ws, snapshot_with_session("active"))
            signal.raise_signal(signum)
            await receive_until(ws, snapshot_with_session("logging_out"))
            closing = await ws.receive(timeout=3)
            assert (closing.type, closing.data) == (aiohttp.WSMsgType.CLOSE, 4001)
        await asyncio.wait_for(task, SHUTDOWN_TIMEOUT_S)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    db = Database(db_path)
    try:
        assert db.load_topics()["session"][0]["state"] == "logging_out"
    finally:
        db.close()
