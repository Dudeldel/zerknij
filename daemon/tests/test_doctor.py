"""`zerknij doctor` (spec §4.4) without real buses, systemctl and network."""

import shutil
import socket
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from aiohttp import web
from pytest_aiohttp import AiohttpServer

from tests.helpers.checks import stub_check
from tests.helpers.clock import FakeClock
from tests.helpers.doctor_lines import line, lines, name, names
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.platform import fake_platform
from tests.helpers.wait import wait_until
from tests.modules.claude.test_checks import CCUSAGE_FIXTURE, fake_ccusage
from tests.modules.claude.test_usage import fixture as usage_fixture
from tests.modules.claude.test_usage import write_credentials
from tests.test_app import NO_BUS, TOKEN, make_daemon
from zerknij import doctor, paths
from zerknij.app import Daemon
from zerknij.config import ApiConfig
from zerknij.core.checks import Check
from zerknij.doctor import (
    check_daemon,
    check_token,
    print_checks,
    run_checks,
)
from zerknij.logging_setup import masker
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.claude.usage import USAGE_URL
from zerknij.platform import paths as platform_paths
from zerknij.platform.service import RestartBy
from zerknij.platform.session_lock import SessionLockSink
from zerknij.sources.session import OK, UNAVAILABLE

pytestmark = pytest.mark.linux_only

NO_SYSTEM_BUS = "unix:path=/nonexistent/zerknij-doctor-system-bus"
NO_SESSION_BUS = "unix:path=/nonexistent/zerknij-doctor-session-bus"


@pytest.fixture
def silent_port() -> Iterator[int]:
    """A TCP port that accepts a connection (`listen` queue) and never answers."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        yield int(sock.getsockname()[1])


def test_check_token_without_file_does_not_create_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir = tmp_path / "config"  # tmp_path already holds the home directory from conftest.py
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    check, token = check_token()
    assert (check.ok, token) == (False, None)
    assert "powstanie przy pierwszym `run`" in line(check)
    assert list(config_dir.iterdir()) == []


def test_check_token_reports_wrong_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "api_token"
    path.write_text(TOKEN + "\n", encoding="ascii")
    path.chmod(0o644)
    check, token = check_token()
    assert (check.ok, token) == (False, None)
    assert "ma uprawnienia 644" in line(check)
    assert TOKEN not in line(check)


async def test_check_daemon_reports_lock_detection_of_daemon(
    private_bus: str, tmp_path: Path
) -> None:
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    try:
        await wait_until(lambda: health_detection(daemon) == {"logind": OK, "gnome": OK}, 3)
        api = ApiConfig(listen=f"127.0.0.1:{daemon.server.bound_port}")
        check = await check_daemon(api, TOKEN)
    finally:
        await daemon.stop()
    detail = f"{api.client_url}, sesja: active, wykrywanie blokady: logind=ok, gnome=ok"
    assert line(check) == f"✔ API daemona: {detail}"


async def test_check_daemon_fails_when_fallback_detection_is_down(
    private_bus: str, tmp_path: Path
) -> None:
    """A terminal may have a session bus and the service not: the daemon's own detection counts."""
    await export_desktop(private_bus, with_gnome=False)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    try:
        expected = {"logind": OK, "gnome": UNAVAILABLE}
        await wait_until(lambda: health_detection(daemon) == expected, 3)
        api = ApiConfig(listen=f"127.0.0.1:{daemon.server.bound_port}")
        check = await check_daemon(api, TOKEN)
    finally:
        await daemon.stop()
    assert not check.ok
    assert line(check).endswith("sesja: active, wykrywanie blokady: logind=ok, gnome=unavailable")


async def test_check_daemon_fails_without_lock_detection(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    await daemon.start()
    try:
        api = ApiConfig(listen=f"127.0.0.1:{daemon.server.bound_port}")
        check = await check_daemon(api, TOKEN)
        rejected = await check_daemon(api, "z" * 40)
    finally:
        await daemon.stop()
    assert not check.ok
    assert "sesja: unknown" in line(check)
    assert line(rejected) == "✘ API daemona: HTTP 401"


async def test_check_daemon_not_running() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]
    check = await check_daemon(ApiConfig(listen=f"127.0.0.1:{free_port}"), TOKEN)
    assert not check.ok
    assert line(check).startswith(f"✘ API daemona: http://127.0.0.1:{free_port}: Cannot connect")


async def test_check_daemon_does_not_hang_on_silent_port(
    silent_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor, "API_TIMEOUT_S", 0.2)
    check = await check_daemon(ApiConfig(listen=f"127.0.0.1:{silent_port}"), TOKEN)
    url = f"http://127.0.0.1:{silent_port}"
    assert line(check) == f"✘ API daemona: {url}: brak odpowiedzi w 0.2 s"


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ('{"topics": []}', "odpowiedź spoza protokołu zerknij"),
        ("[1, 2]", "odpowiedź spoza protokołu zerknij"),
        ("{", "odpowiedź nie jest poprawnym JSON-em"),
    ],
)
async def test_check_daemon_rejects_foreign_service(
    aiohttp_server: AiohttpServer, body: str, detail: str
) -> None:
    async def state(_request: web.Request) -> web.Response:
        return web.Response(text=body, content_type="application/json")

    app = web.Application()
    app.router.add_get("/api/v1/state", state)
    server = await aiohttp_server(app)
    api = ApiConfig(listen=f"127.0.0.1:{server.port}")
    assert line(await check_daemon(api, TOKEN)) == f"✘ API daemona: {api.client_url}: {detail}"


async def test_check_daemon_without_current_health_says_no_current_data(
    aiohttp_server: AiohttpServer,
) -> None:
    body = {
        "topics": {
            "session": {"data": {"state": "active"}},
            "health": {"status": "stale", "data": {"session_detection": {"logind": "ok"}}},
        }
    }

    async def state(_request: web.Request) -> web.Response:
        return web.json_response(body)

    app = web.Application()
    app.router.add_get("/api/v1/state", state)
    server = await aiohttp_server(app)
    api = ApiConfig(listen=f"127.0.0.1:{server.port}")
    detail = f"{api.client_url}, sesja: active, wykrywanie blokady: brak aktualnych danych"
    assert line(await check_daemon(api, TOKEN)) == f"✘ API daemona: {detail}"


async def test_run_checks_is_read_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`doctor` creates nothing, not even the token (only `run` does that)."""
    config_dir, state_dir = tmp_path / "config", tmp_path / "state"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(state_dir))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", NO_SYSTEM_BUS)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    checks = await run_checks()
    assert names(checks) == [
        "config",
        "token API",
        "sekrety",
        "blokada: logind",
        "blokada: GNOME ScreenSaver",
        "usługa systemd",
    ]
    assert not any(check.ok for check in checks)
    assert list(config_dir.iterdir()) == []
    assert not state_dir.exists()


class FixedLock:
    """A `SessionLock` whose diagnosis is fixed (the Linux one is in tests/platform/linux)."""

    async def run(self, sink: SessionLockSink) -> None:
        raise AssertionError("doctor does not run detection")

    async def lock(self) -> None:
        raise AssertionError("doctor does not lock the screen")

    async def diagnose(self) -> list[Check]:
        return [stub_check("blokada: test", True, "a"), stub_check("blokada: test 2", False, "b")]


async def test_run_checks_lists_the_platform_lock_diagnosis(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir, state_dir = tmp_path / "config", tmp_path / "state"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(state_dir))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    checks = await run_checks(platform=fake_platform(session_lock=FixedLock()))
    assert names(checks)[:5] == [
        "config",
        "token API",
        "sekrety",
        "blokada: test",
        "blokada: test 2",
    ]


async def test_run_checks_reports_missing_lock_detection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir, state_dir = tmp_path / "config", tmp_path / "state"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(state_dir))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    checks = await run_checks(platform=fake_platform())
    assert line(checks[3]) == "✘ blokada: Brak wykrywania blokady na tej platformie"
    assert names(checks)[:4] == ["config", "token API", "sekrety", "blokada"]


class FixedService:
    """A `ServiceInstaller` whose diagnosis is fixed (the Linux one is in tests/platform/linux)."""

    def install(self, executable: Path) -> list[str]:
        raise AssertionError("doctor does not install the service")

    def start(self) -> list[str]:
        raise AssertionError("doctor does not start the service")

    def stop(self) -> list[str]:
        raise AssertionError("doctor does not stop the service")

    def uninstall(self) -> list[str]:
        raise AssertionError("doctor does not remove the service")

    def legacy_installed(self) -> bool:
        raise AssertionError("doctor does not look for the old service")

    def legacy_location(self) -> str:
        raise AssertionError("doctor does not look for the old service")

    def retire_legacy(self) -> list[str]:
        raise AssertionError("doctor does not retire the old service")

    def runs_this_process(self) -> bool:
        raise AssertionError("doctor does not ask who runs the process")

    def restart(self) -> RestartBy:
        raise AssertionError("doctor does not restart the service")

    async def diagnose(self) -> list[Check]:
        return [stub_check("usługa: test", True, "a")]


async def test_run_checks_lists_the_platform_service_diagnosis(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    checks = await run_checks(platform=fake_platform(service=FixedService()))
    assert line(checks[-1]) == "✔ usługa: test: a"


async def test_run_checks_reports_missing_service_installer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    checks = await run_checks(platform=fake_platform())
    assert line(checks[-1]) == "✘ usługa: Brak ServiceInstaller na tej platformie"


async def test_log_line_without_journal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config_dir, state_dir = tmp_path / "config", tmp_path / "state"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(state_dir))
    monkeypatch.setattr(platform_paths, "uses_journal", lambda: False)
    checks = await run_checks(platform=fake_platform(service=FixedService()))
    service = lines(checks).index("✔ usługa: test: a")
    assert line(checks[service + 1]) == f"✔ logi: {state_dir / 'logs' / 'zerknij.log'}"


async def test_no_log_line_with_journal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(platform_paths, "uses_journal", lambda: True)
    checks = await run_checks(platform=fake_platform(service=FixedService()))
    assert "logi" not in names(checks)


def test_print_checks_marks_and_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    good = Check("check_name.config", True, "check.path", {"path": "/x/config.yaml"})
    bad = Check("weather.check_name", False, "check.message", {"message": "Open-Meteo: HTTP 503"})
    assert print_checks([good]) == 0
    assert print_checks([good, bad]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "✔ config: /x/config.yaml",
        "✔ config: /x/config.yaml",
        "✘ pogoda: Open-Meteo: HTTP 503",
    ]


# --- Claude (the module's own checks: tests/modules/claude/test_checks.py) ---


@pytest.fixture
def clean_masker() -> Iterator[None]:
    masker.clear()
    yield
    masker.clear()


@pytest.fixture
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """`doctor` clock at 2026-09-29 10:20 (Europe/Warsaw), before the credentials' `VALID_UNTIL`."""
    clock = FakeClock()
    monkeypatch.setattr(doctor, "SystemClock", lambda: clock)
    return clock


def tree(*roots: Path) -> list[tuple[str, bytes | None, int]]:
    """Paths, contents and mode of everything under `roots` (to compare before and after)."""
    found = []
    for root in roots:
        for path in sorted(root.rglob("*")):
            content = path.read_bytes() if path.is_file() else None
            found.append((str(path), content, path.stat().st_mode))
    return found


# The doctor lines of the built-in modules `test_run_checks_with_config_…` builds: the
# default-enabled ones (`claude` among them) and `discord` from its config; `browser` and `tray`
# have no checks.
BUILT_LINES = {
    "claude": ["claude: limity", "claude: ccusage", "claude: hooki"],
    "browser": [],
    "media": ["media (spotify)"],
    "mic": ["mic"],
    "system": ["statystyki komputera"],
    "discord": ["Discord"],
    "macros": ["ulubione makra"],
    "tray": [],
}


@pytest.mark.usefixtures("clean_masker", "fixed_clock")
async def test_run_checks_with_config_adds_claude_checks_and_is_read_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    config_dir, state_dir = tmp_path / "config", tmp_path / "state"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(state_dir))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", NO_SYSTEM_BUS)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    claude_dir = paths.claude_dir()
    claude_dir.mkdir()
    write_credentials(claude_dir / ".credentials.json")
    command = fake_ccusage(tmp_path, f"sys.stdout.write(open({str(CCUSAGE_FIXTURE)!r}).read())")
    config = {"claude": {"ccusage_command": command}, "discord": {}}
    (config_dir / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    route = respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    before = tree(config_dir, claude_dir, Path.home())
    checks = await run_checks()
    # Core checks, then the module lines in registry order, then the trailing core checks. A
    # module this config does not run gives one `moduł <id>` line.
    assert BUILT_LINES.keys() <= {module.id for module in BUILTIN_MODULES}
    module_lines = [
        line
        for module in BUILTIN_MODULES
        for line in BUILT_LINES.get(module.id, [f"moduł {module.id}"])
    ]
    assert names(checks) == [
        "config",
        "token API",
        "sekrety",
        "blokada: logind",
        "blokada: GNOME ScreenSaver",
        *module_lines,
        "ekran USB: ModemManager",
        "usługa systemd",
    ]
    by_name = {name(check): check for check in checks}
    assert by_name["claude: limity"].ok and by_name["claude: ccusage"].ok
    # No session bus in this test: the module's line reports it.
    assert line(by_name["Discord"]) == "✘ Discord: brak szyny sesji DBus"
    assert route.call_count == 1
    assert tree(config_dir, claude_dir, Path.home()) == before
    assert not state_dir.exists()


def health_detection(daemon: Daemon) -> dict[str, str] | None:
    state = daemon.store.get("health")
    if state is None or state.data is None:
        return None
    detection: dict[str, str] = state.data["session_detection"]
    return detection
