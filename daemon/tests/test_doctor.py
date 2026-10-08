"""`deskstation doctor` (spec §4.4) bez prawdziwych szyn, systemctl i sieci."""

import json
import os
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import yaml
from aiohttp import web
from pytest_aiohttp import AiohttpServer

from deskstation import claude_hooks, doctor, paths
from deskstation.app import Daemon
from deskstation.config import ApiConfig, ClaudeConfig, Config
from deskstation.core.clock import TZ
from deskstation.doctor import (
    Check,
    check_ccusage,
    check_claude_hooks,
    check_claude_usage,
    check_daemon,
    check_gnome,
    check_logind,
    check_service,
    check_token,
    print_checks,
    run_checks,
)
from deskstation.integrations.anthropic_usage import USAGE_URL
from deskstation.integrations.claude_credentials import EXPIRED_MESSAGE, MISSING_MESSAGE
from deskstation.logging_setup import masker
from deskstation.sources.session import OK, UNAVAILABLE
from tests.helpers.clock import FakeClock
from tests.helpers.fake_dbus import SESSION_PATH, UID, export_desktop
from tests.helpers.wait import wait_until
from tests.sources.test_claude_usage import EXPIRED_AT, write_credentials
from tests.sources.test_claude_usage import TOKEN as CLAUDE_TOKEN
from tests.sources.test_claude_usage import fixture as usage_fixture
from tests.test_app import NO_BUS, TOKEN, make_daemon

NO_SYSTEM_BUS = "unix:path=/nonexistent/deskstation-doctor-system-bus"
NO_SESSION_BUS = "unix:path=/nonexistent/deskstation-doctor-session-bus"


@pytest.fixture
def silent_socket() -> Iterator[tuple[socket.socket, str]]:
    """Gniazdo unix, które przyjmuje połączenie (kolejka `listen`) i nigdy nie odpowiada."""
    with tempfile.TemporaryDirectory(prefix="ds-doctor-") as tmpdir:
        path = os.path.join(tmpdir, "bus")
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(path)
            sock.listen(8)
            yield sock, path


@pytest.fixture
def silent_port() -> Iterator[int]:
    """Port TCP, który przyjmuje połączenie (kolejka `listen`) i nigdy nie odpowiada."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        yield int(sock.getsockname()[1])


def test_check_token_without_file_does_not_create_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir = tmp_path / "config"  # w tmp_path leży już katalog domowy z conftest.py
    config_dir.mkdir()
    monkeypatch.setenv("DESKSTATION_CONFIG_DIR", str(config_dir))
    check, token = check_token()
    assert (check.ok, token) == (False, None)
    assert "powstanie przy pierwszym `run`" in check.detail
    assert list(config_dir.iterdir()) == []


def test_check_token_reports_wrong_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DESKSTATION_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "api_token"
    path.write_text(TOKEN + "\n", encoding="ascii")
    path.chmod(0o644)
    check, token = check_token()
    assert (check.ok, token) == (False, None)
    assert "ma uprawnienia 644" in check.detail
    assert TOKEN not in check.detail


async def test_lock_checks_read_fake_desktop(
    private_bus: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", private_bus)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    await export_desktop(private_bus)
    assert await check_logind(UID) == Check(
        "blokada: logind", True, f"sesja {SESSION_PATH}, LockedHint=False"
    )
    assert await check_gnome() == Check("blokada: GNOME ScreenSaver", True, "GetActive=False")


async def test_lock_checks_without_services_fail(
    private_bus: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", private_bus)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    logind_check, gnome_check = await check_logind(UID), await check_gnome()
    assert not logind_check.ok and "ServiceUnknown" in logind_check.detail
    assert not gnome_check.ok and "ServiceUnknown" in gnome_check.detail


async def test_unresponsive_bus_does_not_hang_doctor(
    silent_socket: tuple[socket.socket, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _sock, path = silent_socket
    monkeypatch.setattr(doctor, "CALL_TIMEOUT_S", 0.2)
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", f"unix:path={path}")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={path}")
    assert await check_logind(UID) == Check(
        "blokada: logind", False, "szyna systemowa nie odpowiada w 0.2 s"
    )
    assert await check_gnome() == Check(
        "blokada: GNOME ScreenSaver", False, "szyna sesji nie odpowiada w 0.2 s"
    )


@pytest.mark.parametrize(
    ("stdout", "ok", "hint"),
    [
        ("active\n", True, ""),
        ("inactive\n", False, " (instalacja: deskstation install-service)"),
        ("activating\n", False, " (logi: journalctl --user -u deskstation)"),
        ("failed\n", False, " (logi: journalctl --user -u deskstation)"),
    ],
)
def test_check_service_reads_is_active(
    monkeypatch: pytest.MonkeyPatch, stdout: str, ok: bool, hint: str
) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0 if ok else 3, stdout=stdout, stderr="")

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", fake_run)
    state = stdout.strip()
    assert check_service() == Check("usługa systemd", ok, f"deskstation.service: {state}{hint}")
    [(command, kwargs)] = calls
    assert command == ["systemctl", "--user", "is-active", "deskstation.service"]
    assert kwargs["timeout"] == doctor.SYSTEMCTL_TIMEOUT_S


def test_check_service_survives_hanging_systemctl(monkeypatch: pytest.MonkeyPatch) -> None:
    def hanging_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", hanging_run)
    assert check_service() == Check("usługa systemd", False, "systemctl nie odpowiada w 5 s")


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
    assert check == Check("API daemona", True, detail)


async def test_check_daemon_fails_when_fallback_detection_is_down(
    private_bus: str, tmp_path: Path
) -> None:
    """Terminal może mieć szynę sesji, a usługa nie: liczy się wykrywanie w samym daemonie."""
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
    assert check.detail.endswith("sesja: active, wykrywanie blokady: logind=ok, gnome=unavailable")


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
    assert "sesja: unknown" in check.detail
    assert rejected == Check("API daemona", False, "HTTP 401")


async def test_check_daemon_not_running() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]
    check = await check_daemon(ApiConfig(listen=f"127.0.0.1:{free_port}"), TOKEN)
    assert not check.ok
    assert check.detail.startswith(f"http://127.0.0.1:{free_port}: Cannot connect")


async def test_check_daemon_does_not_hang_on_silent_port(
    silent_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor, "API_TIMEOUT_S", 0.2)
    check = await check_daemon(ApiConfig(listen=f"127.0.0.1:{silent_port}"), TOKEN)
    url = f"http://127.0.0.1:{silent_port}"
    assert check == Check("API daemona", False, f"{url}: brak odpowiedzi w 0.2 s")


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ('{"topics": []}', "odpowiedź spoza protokołu deskstation"),
        ("[1, 2]", "odpowiedź spoza protokołu deskstation"),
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
    assert await check_daemon(api, TOKEN) == Check(
        "API daemona", False, f"{api.client_url}: {detail}"
    )


async def test_run_checks_is_read_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`doctor` niczego nie tworzy, także tokenu (to robi tylko `run`)."""
    config_dir, state_dir = tmp_path / "config", tmp_path / "state"
    config_dir.mkdir()
    monkeypatch.setenv("DESKSTATION_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("DESKSTATION_STATE_DIR", str(state_dir))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", NO_SYSTEM_BUS)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    checks = await run_checks()
    assert [check.name for check in checks] == [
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


def test_print_checks_marks_and_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    good = Check("config", True, "/x/config.yaml")
    bad = Check("pogoda", False, "Open-Meteo: HTTP 503")
    assert print_checks([good]) == 0
    assert print_checks([good, bad]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "✔ config: /x/config.yaml",
        "✔ config: /x/config.yaml",
        "✘ pogoda: Open-Meteo: HTTP 503",
    ]


# --- Claude ---

CCUSAGE_FIXTURE = Path(__file__).parent / "fixtures" / "ccusage_daily.json"
HOOKS_HINT = "(deskstation claude-hooks install)"


@pytest.fixture
def clean_masker() -> Iterator[None]:
    masker.clear()
    yield
    masker.clear()


@pytest.fixture
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Zegar `doctor` na 2026-09-29 10:20 (Europe/Warsaw), przed `VALID_UNTIL` poświadczeń."""
    clock = FakeClock()
    monkeypatch.setattr(doctor, "SystemClock", lambda: clock)
    return clock


def fake_ccusage(directory: Path, body: str) -> list[str]:
    """Atrapa ccusage w tmp_path: prawdziwy ccusage w testach nie startuje."""
    script = directory / "ccusage-atrapa"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o700)
    return [str(script)]


def claude_config(credentials: Path, command: list[str] | None = None) -> Config:
    return Config(
        claude=ClaudeConfig(
            credentials_file=credentials, ccusage_command=command or ["/nonexistent/ccusage"]
        )
    )


@pytest.mark.usefixtures("clean_masker", "fixed_clock")
async def test_check_claude_usage_reports_limits_without_token(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials)
    route = respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    check = await check_claude_usage(claude_config(credentials))
    detail = "5h: 23% (reset 16:00), tydzień: 42% (reset wt 11:00), token ważny do 2026-10-01 18:00"
    assert check == Check("claude: limity", True, detail)
    assert CLAUDE_TOKEN not in check.detail
    assert route.call_count == 1
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {CLAUDE_TOKEN}"


@pytest.mark.usefixtures("clean_masker", "fixed_clock")
async def test_check_claude_usage_shows_dash_for_missing_values(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials, expires_at=None)
    usage = usage_fixture()
    usage["five_hour"] = None
    usage["seven_day"]["resets_at"] = None
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage))
    check = await check_claude_usage(claude_config(credentials))
    detail = "5h: — (reset —), tydzień: 42% (reset —), token ważny do —"
    assert check == Check("claude: limity", True, detail)


@pytest.mark.usefixtures("clean_masker", "fixed_clock")
async def test_check_claude_usage_expired_token_makes_no_request(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials, expires_at=EXPIRED_AT)
    check = await check_claude_usage(claude_config(credentials))
    assert check == Check("claude: limity", False, EXPIRED_MESSAGE)
    assert len(respx_mock.calls) == 0  # niezamockowane zapytanie i tak byłoby błędem testu


@pytest.mark.usefixtures("clean_masker", "fixed_clock")
async def test_check_claude_usage_http_401(tmp_path: Path, respx_mock: respx.MockRouter) -> None:
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials)
    respx_mock.get(USAGE_URL).mock(
        return_value=httpx.Response(401, text=f"zły token {CLAUDE_TOKEN}")
    )
    check = await check_claude_usage(claude_config(credentials))
    assert check == Check("claude: limity", False, "Anthropic: HTTP 401")


@pytest.mark.usefixtures("clean_masker", "fixed_clock")
async def test_check_claude_usage_without_credentials_file(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    check = await check_claude_usage(claude_config(tmp_path / "brak.json"))
    assert check == Check("claude: limity", False, MISSING_MESSAGE)
    assert len(respx_mock.calls) == 0


async def test_check_ccusage_reports_costs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock(datetime(2026, 10, 2, 12, 0, tzinfo=TZ))
    monkeypatch.setattr(doctor, "SystemClock", lambda: clock)
    command = fake_ccusage(tmp_path, f"cat '{CCUSAGE_FIXTURE}'")
    check = await check_ccusage(claude_config(tmp_path / "c.json", command))
    detail = "dziś: 300 000 tokenów, $1.25; miesiąc: $13.60 (szacunek po cenach API)"
    assert check == Check("claude: ccusage", True, detail)


async def test_check_ccusage_exit_code(tmp_path: Path) -> None:
    command = fake_ccusage(tmp_path, "echo tajne >&2; exit 1")
    check = await check_ccusage(claude_config(tmp_path / "c.json", command))
    assert check == Check("claude: ccusage", False, "ccusage: kod wyjścia 1")


def install_hooks() -> None:
    """Jak `deskstation claude-hooks install` z domyślnym API, na plikach z `isolated_home`."""
    claude_hooks.install(
        paths.claude_settings_file(),
        paths.claude_hook_script().absolute(),
        token_file=paths.api_token_file().absolute(),
        url=f"{ApiConfig().client_url}{claude_hooks.HOOK_URL_PATH}",
        now=datetime(2026, 10, 2, 12, 0),
    )


@pytest.fixture
def with_curl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")


def stale_script_detail() -> str:
    return f"skrypt {paths.claude_hook_script().absolute()} nieaktualny {HOOKS_HINT}"


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_after_install() -> None:
    install_hooks()
    detail = f"6 hooków, skrypt {paths.claude_hook_script().absolute()}"
    assert check_claude_hooks(ApiConfig()) == Check("claude: hooki", True, detail)


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_without_settings() -> None:
    events = "SessionStart, UserPromptSubmit, Notification, PostToolUse, Stop, SessionEnd"
    assert check_claude_hooks(ApiConfig()) == Check(
        "claude: hooki", False, f"brak hooków: {events} {HOOKS_HINT}"
    )
    assert not paths.claude_settings_file().exists()
    assert not paths.claude_hook_script().exists()


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_missing_stop() -> None:
    install_hooks()
    settings = paths.claude_settings_file()
    document = json.loads(settings.read_text(encoding="utf-8"))
    del document["hooks"]["Stop"]
    settings.write_text(json.dumps(document), encoding="utf-8")
    assert check_claude_hooks(ApiConfig()) == Check(
        "claude: hooki", False, f"brak hooków: Stop {HOOKS_HINT}"
    )


@pytest.mark.usefixtures("with_curl")
@pytest.mark.parametrize("change", ["mode", "content", "missing"])
def test_check_claude_hooks_stale_script(change: str) -> None:
    install_hooks()
    script = paths.claude_hook_script()
    if change == "mode":
        script.chmod(0o755)
    elif change == "content":
        script.write_text(script.read_text() + "# zmiana\n")
    else:
        script.unlink()
    assert check_claude_hooks(ApiConfig()) == Check("claude: hooki", False, stale_script_detail())


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_script_for_other_api_address() -> None:
    install_hooks()
    check = check_claude_hooks(ApiConfig(listen="127.0.0.1:9999"))
    assert check == Check("claude: hooki", False, stale_script_detail())


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_bad_json() -> None:
    settings = paths.claude_settings_file()
    settings.parent.mkdir(parents=True)
    settings.write_text('{"hooks": ', encoding="utf-8")
    with pytest.raises(claude_hooks.HooksError) as info:
        claude_hooks.load_settings(settings)
    assert check_claude_hooks(ApiConfig()) == Check("claude: hooki", False, str(info.value))
    assert settings.read_text(encoding="utf-8") == '{"hooks": '


def test_check_claude_hooks_without_curl(monkeypatch: pytest.MonkeyPatch) -> None:
    install_hooks()
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert check_claude_hooks(ApiConfig()) == Check("claude: hooki", False, "brak curl w PATH")


def tree(*roots: Path) -> list[tuple[str, bytes | None, int]]:
    """Ścieżki, treść i tryb wszystkiego pod `roots` (do porównania przed i po)."""
    found = []
    for root in roots:
        for path in sorted(root.rglob("*")):
            content = path.read_bytes() if path.is_file() else None
            found.append((str(path), content, path.stat().st_mode))
    return found


@pytest.mark.usefixtures("clean_masker", "fixed_clock")
async def test_run_checks_with_config_adds_claude_checks_and_is_read_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    config_dir, state_dir = tmp_path / "config", tmp_path / "state"
    config_dir.mkdir()
    monkeypatch.setenv("DESKSTATION_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("DESKSTATION_STATE_DIR", str(state_dir))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", NO_SYSTEM_BUS)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    claude_dir = paths.claude_dir()
    claude_dir.mkdir()
    write_credentials(claude_dir / ".credentials.json")
    command = fake_ccusage(tmp_path, f"cat '{CCUSAGE_FIXTURE}'")
    config = {"claude": {"ccusage_command": command}}
    (config_dir / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    route = respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    before = tree(config_dir, claude_dir, Path.home())
    checks = await run_checks()
    assert [check.name for check in checks] == [
        "config",
        "token API",
        "sekrety",
        "blokada: logind",
        "blokada: GNOME ScreenSaver",
        "pogoda",
        "Jira",
        "dev_repo",
        "Bitbucket",
        "google",
        "claude: limity",
        "claude: ccusage",
        "claude: hooki",
        "media (spotify)",
        "mic",
        "statystyki komputera",
        "ulubione makra",
        "ekran USB: ModemManager",
        "usługa systemd",
    ]
    by_name = {check.name: check for check in checks}
    assert by_name["claude: limity"].ok and by_name["claude: ccusage"].ok
    assert route.call_count == 1
    assert tree(config_dir, claude_dir, Path.home()) == before
    assert not state_dir.exists()


def health_detection(daemon: Daemon) -> dict[str, str] | None:
    state = daemon.store.get("health")
    if state is None or state.data is None:
        return None
    detection: dict[str, str] = state.data["session_detection"]
    return detection
