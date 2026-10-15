"""The whole daemon: API + session on a private bus, lock, stop, state restore."""

import asyncio
import json
import signal
import socket
import sqlite3
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx
import structlog

from tests.helpers.chat import FakeChatApi, iso, membership
from tests.helpers.chat import message as chat_message
from tests.helpers.chat import space as chat_space
from tests.helpers.config import make_config
from tests.helpers.fake_dbus import UID, export_desktop
from tests.helpers.google import token_info
from tests.helpers.platform import fake_platform
from tests.helpers.tasks import task, task_list
from tests.helpers.wait import wait_until
from tests.sources.test_weather import forecast
from zerknij import __version__, app
from zerknij.app import SHUTDOWN_TIMEOUT_S, Daemon, StartupError, run_daemon
from zerknij.config import (
    BROWSER_SECTION,
    ApiConfig,
    BrowserConfig,
    CalendarConfig,
    ChatConfig,
    ClaudeConfig,
    DiscordConfig,
    DisplayUsbConfig,
    GoogleAccountConfig,
    GoogleAccountName,
    TasksConfig,
    WeatherConfig,
    known_sections,
)
from zerknij.core.clock import Clock, SystemClock
from zerknij.core.db import Database
from zerknij.core.modules import Module
from zerknij.core.store import RESTORED
from zerknij.core.topics import ErrorKind, TopicStatus
from zerknij.hubs.base import ExtensionHub
from zerknij.hubs.browser import ExtensionUrlOpener
from zerknij.integrations.anthropic_usage import USAGE_URL
from zerknij.integrations.google_account import GoogleAccount
from zerknij.integrations.google_auth import (
    SCOPE_CALENDAR,
    SCOPE_TASKS,
    SCOPES_CHAT,
    SCOPES_IDENTITY,
    write_token_file,
)
from zerknij.integrations.google_calendar import EVENTS_URL
from zerknij.integrations.google_tasks import API as TASKS_API
from zerknij.integrations.http_client import make_http_client
from zerknij.integrations.openmeteo import FORECAST_URL
from zerknij.modules import BUILTIN_MODULES
from zerknij.platform import Platform
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux.session_lock import LinuxSessionLock
from zerknij.secrets import Secrets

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
    weather: WeatherConfig | None = None,
    http_factory: Callable[[], httpx.AsyncClient] = make_http_client,
    secrets: Secrets | None = None,
    extension_hubs: Sequence[ExtensionHub] = (),
    clock: Clock | None = None,
    platform: Platform | None = None,
    modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES,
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
    )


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
            assert hello["topics"] == [
                "session",
                "clock",
                "weather",
                "jira",
                "bitbucket",
                "calendar",
                "chat",
                "tasks",
                "claude_sessions",
                "claude_usage",
                "messengers",
                "discord",
                "mail",
                "media",
                "mic",
                "system",
                "macros",
                "health",
            ]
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
    assert daemon.claude_sessions.topic == "claude_sessions"


async def test_daemon_publishes_claude_usage_from_its_own_client(
    private_bus: str, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    await export_desktop(private_bus)
    credentials = tmp_path / ".credentials.json"
    oauth = {"accessToken": "sk-ant-oat01-SYNTETYCZNY-0000", "expiresAt": 4102444800000}
    credentials.write_text(json.dumps({"claudeAiOauth": oauth}), encoding="utf-8")
    usage = json.loads((Path(__file__).parent / "fixtures" / "claude_usage.json").read_text())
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


async def test_first_client_gets_restored_weather(
    private_bus: str, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    """The `weather` section enables the source on its own HTTP client; after a restart the first
    client gets the last good state as `stale` before the source reads a new one (spec §11)."""
    await export_desktop(private_bus)
    route = respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    first = make_daemon(private_bus, tmp_path / "state.db", weather=WEATHER)
    await first.start()
    try:
        await wait_until(lambda: status(first, "weather") == TopicStatus.OK, timeout=3)
    finally:
        await first.stop()
    assert route.calls.last.request.headers["User-Agent"] == f"zerknij/{__version__}"
    fresh = first.store.get("weather")
    assert fresh is not None

    async def no_answer(_request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()  # Open-Meteo does not answer; `stop()` cancels it
        raise AssertionError("unreachable")

    route.mock(side_effect=no_answer)
    second = make_daemon(private_bus, tmp_path / "state.db", weather=WEATHER)
    await second.start()
    try:
        url = f"http://127.0.0.1:{second.server.bound_port}/api/v1/state"
        async with aiohttp.ClientSession(headers=AUTH) as http, http.get(url) as response:
            body = await response.json()
    finally:
        await second.stop()
    weather = body["topics"]["weather"]
    assert weather["status"] == "stale"
    assert weather["data"] == fresh.data
    assert weather["error"]["message"] == RESTORED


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
    assert daemon.launcher is daemon.platform.launcher
    launched: list[list[str]] = []

    async def record(argv: Sequence[str]) -> None:
        launched.append(list(argv))

    monkeypatch.setattr(daemon.launcher, "launch", record)
    try:
        assert isinstance(daemon.opener, ExtensionUrlOpener)
        await daemon.opener.open("https://example.com/a")
    finally:
        daemon.db.close()
    assert launched == [["my-chrome", "--incognito", "https://example.com/a"]]


def test_make_daemon_passes_extra_sections_to_config(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", browser=BrowserConfig(chrome_command=["x"]))
    try:
        browser = daemon.config.section(BROWSER_SECTION)
        assert browser is not None and browser.chrome_command == ["x"]
    finally:
        daemon.db.close()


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


def test_platform_without_media_control_is_startup_error(tmp_path: Path) -> None:
    config = make_config(api=ApiConfig(listen="127.0.0.1:0"), claude=fake_claude())
    db_path = tmp_path / "state.db"
    platform = fake_platform(session_lock=object())
    with pytest.raises(StartupError, match="Brak MediaControl na tej platformie"):
        Daemon(config, token=TOKEN, db_path=db_path, platform=platform)
    assert not db_path.exists()


def test_platform_without_microphone_is_startup_error(tmp_path: Path) -> None:
    config = make_config(api=ApiConfig(listen="127.0.0.1:0"), claude=fake_claude())
    db_path = tmp_path / "state.db"
    platform = fake_platform(session_lock=object(), media=object())
    with pytest.raises(StartupError, match="Brak Microphone na tej platformie"):
        Daemon(config, token=TOKEN, db_path=db_path, platform=platform)
    assert not db_path.exists()


def test_platform_without_app_launcher_is_startup_error(tmp_path: Path) -> None:
    config = make_config(api=ApiConfig(listen="127.0.0.1:0"), claude=fake_claude())
    db_path = tmp_path / "state.db"
    platform = fake_platform(session_lock=object(), media=object(), microphone=object())
    with pytest.raises(StartupError, match="Brak AppLauncher na tej platformie"):
        Daemon(config, token=TOKEN, db_path=db_path, platform=platform)
    assert not db_path.exists()


def test_platform_without_system_stats_is_startup_error(tmp_path: Path) -> None:
    config = make_config(api=ApiConfig(listen="127.0.0.1:0"), claude=fake_claude())
    db_path = tmp_path / "state.db"
    platform = fake_platform(
        session_lock=object(), media=object(), microphone=object(), launcher=object()
    )
    with pytest.raises(StartupError, match="Brak SystemStats na tej platformie"):
        Daemon(config, token=TOKEN, db_path=db_path, platform=platform)
    assert not db_path.exists()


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


def test_platform_without_notification_monitor_is_startup_error_with_discord(
    tmp_path: Path,
) -> None:
    config = make_config(
        api=ApiConfig(listen="127.0.0.1:0"), claude=fake_claude(), discord=DiscordConfig()
    )
    db_path = tmp_path / "state.db"
    platform = fake_platform(
        session_lock=object(),
        media=object(),
        microphone=object(),
        launcher=object(),
        stats=object(),
        serial=object(),
    )
    with pytest.raises(StartupError, match="Brak NotificationMonitor na tej platformie"):
        Daemon(config, token=TOKEN, db_path=db_path, platform=platform)
    assert not db_path.exists()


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
    task = asyncio.create_task(run_daemon(config, token=TOKEN, secrets=Secrets(), db_path=db_path))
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


# --- M3: Google (calendar, chat, tasks) --------------------------------------------------------

GOOGLE_EMAIL = "a@example.com"  # address from the synthetic token (`tests.helpers.google`)
PRIVATE_EMAIL = "b@example.com"
GOOGLE_TOPICS = ("calendar", "chat", "tasks")
ALL_GOOGLE_SCOPES = sorted({*SCOPES_IDENTITY, SCOPE_CALENDAR, *SCOPES_CHAT, SCOPE_TASKS})


def google_sections(*, tasks_account: GoogleAccountName = "work") -> dict[str, Any]:
    accounts = {"work": GoogleAccountConfig(email=GOOGLE_EMAIL)}
    if tasks_account == "private":
        accounts["private"] = GoogleAccountConfig(email=PRIVATE_EMAIL)
    return {
        "google": {"accounts": accounts},
        "calendar": CalendarConfig(),
        "chat": ChatConfig(),
        "tasks": TasksConfig(account=tasks_account),
    }


@pytest.fixture
def google_config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    return config_dir


class RecordedAccounts:
    """Replacement for `app.GoogleAccount` that remembers the accounts it created."""

    def __init__(self) -> None:
        self.created: list[GoogleAccount] = []

    def __call__(self, *args: Any, **kwargs: Any) -> GoogleAccount:
        account = GoogleAccount(*args, **kwargs)
        self.created.append(account)
        return account


async def test_without_google_sections_topics_are_disabled_and_actions_missing(
    private_bus: str, tmp_path: Path
) -> None:
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    assert daemon.calendar is None
    await daemon.start()
    try:
        for topic in GOOGLE_TOPICS:
            state = daemon.store.get(topic)
            assert state is not None and state.status == TopicStatus.DISABLED
            assert state.error is not None
            assert state.error.message == f"Brak sekcji {topic} w config.yaml"
    finally:
        await daemon.stop()
    names = daemon.registry.names()
    assert "chat.open" not in names
    assert not any(name.startswith("tasks.") for name in names)


async def test_google_without_token_files_starts_with_auth_errors(
    private_bus: str, tmp_path: Path, google_config_dir: Path
) -> None:
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db", **google_sections())
    await daemon.start()
    try:

        def error_kind(topic: str) -> ErrorKind | None:
            state = daemon.store.get(topic)
            return None if state is None or state.error is None else state.error.kind

        await wait_until(
            lambda: all(error_kind(topic) == ErrorKind.AUTH for topic in GOOGLE_TOPICS),
            timeout=3,
        )
        for topic in GOOGLE_TOPICS:
            state = daemon.store.get(topic)
            assert state is not None and state.error is not None
            assert state.status == TopicStatus.ERROR
            assert "brak tokenu" in state.error.message

        def health_sources() -> dict[str, Any] | None:
            health = daemon.store.get("health")
            if health is None or health.data is None:
                return None
            sources: dict[str, Any] = health.data["sources"]
            return sources

        await wait_until(
            lambda: (
                (sources := health_sources()) is not None
                and all(sources[topic]["error"]["kind"] == "auth" for topic in GOOGLE_TOPICS)
            ),
            timeout=3,
        )
    finally:
        await daemon.stop()
    assert {"chat.open", "tasks.complete", "tasks.uncomplete"} <= set(daemon.registry.names())


async def test_each_google_topic_gets_its_own_http_client_closed_by_stop(
    private_bus: str, tmp_path: Path, google_config_dir: Path
) -> None:
    await export_desktop(private_bus)
    factory = RecordingFactory()
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        http_factory=factory,
        **google_sections(tasks_account="private"),
    )
    assert len(factory.clients) == 5  # calendar, chat, tasks, Claude limits and cover art
    assert len(set(map(id, factory.clients))) == 5
    await daemon.start()
    await daemon.stop()
    assert all(client.is_closed for client in factory.clients)


async def test_calendar_and_chat_share_one_google_account(
    tmp_path: Path, google_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = RecordedAccounts()
    monkeypatch.setattr(app, "GoogleAccount", recorded)
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **google_sections(tasks_account="private"))
    try:
        assert [account.name for account in recorded.created] == ["work", "private"]
        work, private = recorded.created
        assert work._email == GOOGLE_EMAIL
        assert work._token_path == google_config_dir / "google" / "token-work.json"
        assert private._token_path == google_config_dir / "google" / "token-private.json"
        assert daemon.calendar is not None
        assert daemon.calendar._client._account is work
    finally:
        daemon.db.close()


async def test_one_google_account_for_all_topics_on_work(
    tmp_path: Path, google_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = RecordedAccounts()
    monkeypatch.setattr(app, "GoogleAccount", recorded)
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **google_sections())
    daemon.db.close()
    assert [account.name for account in recorded.created] == ["work"]


async def test_only_accounts_of_enabled_topics_are_created(
    tmp_path: Path, google_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = RecordedAccounts()
    monkeypatch.setattr(app, "GoogleAccount", recorded)
    sections = google_sections(tasks_account="private")
    del sections["calendar"], sections["chat"]
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **sections)
    try:
        assert [account.name for account in recorded.created] == ["private"]
        assert daemon.calendar is None
        assert status(daemon, "calendar") == TopicStatus.DISABLED
        assert status(daemon, "chat") == TopicStatus.DISABLED
        assert "chat.open" not in daemon.registry.names()
        assert "tasks.complete" in daemon.registry.names()
    finally:
        daemon.db.close()


async def test_stop_closes_calendar_reminders(
    private_bus: str, tmp_path: Path, google_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db", **google_sections())
    calendar = daemon.calendar
    assert calendar is not None
    closed: list[bool] = []
    real_close = calendar.close

    def recording_close() -> None:
        # The sources are already stopped when the reminder timers are cancelled.
        closed.append(all(task.done() for task in daemon.supervisor._tasks))
        real_close()

    monkeypatch.setattr(calendar, "close", recording_close)
    await daemon.start()
    await daemon.stop()
    assert closed == [True]


def meet_event(start: datetime) -> dict[str, Any]:
    return {
        "kind": "calendar#event",
        "id": "ev1",
        "status": "confirmed",
        "summary": "Spotkanie syntetyczne",
        "hangoutLink": "https://meet.google.com/aaa-bbbb-ccc",
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": (start + timedelta(minutes=30)).isoformat()},
        "organizer": {"email": "boss@example.com", "displayName": "Szef"},
    }


def install_google_apis(router: respx.MockRouter) -> FakeChatApi:
    now = datetime.now(UTC)
    router.get(EVENTS_URL).mock(
        return_value=httpx.Response(
            200, json={"kind": "calendar#events", "items": [meet_event(now + timedelta(hours=2))]}
        )
    )
    router.get(f"{TASKS_API}/users/@me/lists").mock(
        return_value=httpx.Response(200, json={"items": [task_list("L1", "Praca")]})
    )
    router.get(f"{TASKS_API}/lists/L1/tasks").mock(
        return_value=httpx.Response(200, json={"items": [task("t1", "001"), task("t2", "002")]})
    )
    chat = FakeChatApi()
    chat.add_space(
        chat_space("S1", now - timedelta(minutes=1), name="Zespół"),
        last_read=iso(now - timedelta(hours=1)),
        messages=[chat_message("S1", "m1", now - timedelta(minutes=1))],
        members=[membership("S1", "users/2", "Nadawca")],
    )
    chat.install(router)
    return chat


async def test_google_topics_ok_and_redacted_with_counts_when_locked(
    private_bus: str,
    tmp_path: Path,
    google_config_dir: Path,
    respx_mock: respx.MockRouter,
) -> None:
    write_token_file(
        google_config_dir / "google" / "token-work.json", token_info(scopes=ALL_GOOGLE_SCOPES)
    )
    install_google_apis(respx_mock)
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(private_bus, tmp_path / "state.db", **google_sections())
    await daemon.start()
    try:
        await wait_until(
            lambda: all(status(daemon, topic) == TopicStatus.OK for topic in GOOGLE_TOPICS),
            timeout=5,
        )
        await wait_until(daemon.hub.active, timeout=3)
        url = f"http://127.0.0.1:{daemon.server.bound_port}/api/v1/state"
        async with aiohttp.ClientSession(headers=AUTH) as http:
            async with http.get(url) as response:
                active = (await response.json())["topics"]
            desktop.session.set_locked(True)
            await wait_until(lambda: not daemon.hub.active(), timeout=3)
            async with http.get(url) as response:
                locked = (await response.json())["topics"]
    finally:
        await daemon.stop()
        desktop.bus.disconnect()
    assert [event["id"] for event in active["calendar"]["data"]["events"]] == ["ev1"]
    assert active["chat"]["data"]["unread_total"] == 1
    assert [item["id"] for item in active["tasks"]["data"]["tasks"]] == ["L1/t1", "L1/t2"]
    assert {topic: locked[topic]["status"] for topic in GOOGLE_TOPICS} == dict.fromkeys(
        GOOGLE_TOPICS, "redacted"
    )
    assert locked["calendar"]["data"] == {"count": 1}
    assert locked["chat"]["data"] == {"count": 1}
    assert locked["tasks"]["data"] == {"count": 2}
