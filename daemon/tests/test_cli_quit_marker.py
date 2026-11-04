"""Quit until the next login (tray plan T3): `run` skips while the quit marker names this login;
`ui` and `settings` with a marker start the service and wait; `install-service` removes it.

Fakes for the login, the service, the launcher and the waits; the config and state directories in
`tmp_path`. Neutral: the same on both systems.
"""

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn

import pytest
from aiohttp import web
from pytest_aiohttp import AiohttpServer
from structlog.testing import capture_logs

from tests.helpers.platform import fake_platform
from zerknij import bundle_commands, cli, paths, quit_marker
from zerknij.api.auth import ensure_api_token
from zerknij.config import ConfigError
from zerknij.logging_setup import SecretMasker
from zerknij.platform.service import ServiceError
from zerknij.quit_marker import QUIT_MARKER_FILE
from zerknij.settings.access import CODE_PATH

LOGIN = "2-133500000000000000"
OTHER_LOGIN = "2-133400000000000000"


class FakeService:
    """The `ServiceInstaller` calls these commands make, recorded in `events` with whether the
    quit marker was still there at that moment."""

    def __init__(
        self, events: list[Any], state_dir: Path, *, start_error: ServiceError | None = None
    ) -> None:
        self.events = events
        self.state_dir = state_dir
        self.start_error = start_error

    def _record(self, name: str) -> None:
        self.events.append((name, quit_marker.exists(self.state_dir)))

    def start(self) -> list[str]:
        self._record("start")
        if self.start_error is not None:
            raise self.start_error
        return ["Uruchomiono zadanie Zerknij"]

    def install(self, executable: Path) -> list[str]:
        self._record("install")
        return ["zainstalowano"]

    def retire_legacy(self) -> list[str]:
        return []

    def legacy_installed(self) -> bool:
        return False


class FakeLauncher:
    """An `AppLauncher` that must not be used: `open_ui` and `open_settings` are faked."""


@pytest.fixture
def dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    config, state = tmp_path / "config", tmp_path / "state"
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(state))
    config.mkdir()
    state.mkdir()
    return SimpleNamespace(config=config, state=state, marker=state / QUIT_MARKER_FILE)


@pytest.fixture
def events() -> list[Any]:
    return []


# --- run ---


@pytest.fixture
def quiet_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """No global logging setup and a local masker, as in `test_cli_secrets`.

    No log file either: on Windows `_startup_failed` would log `startup_failed` into it, an
    extra event in the captured lists.
    """
    monkeypatch.setattr(cli, "configure_logging", lambda level, *, log_file=None: None)
    monkeypatch.setattr(cli, "masker", SecretMasker())
    monkeypatch.setattr(paths, "log_file", lambda: None)


def refuse(name: str) -> Callable[..., NoReturn]:
    def call(*args: object, **kwargs: object) -> NoReturn:
        pytest.fail(f"run went on to {name}")

    return call


@pytest.fixture
def start_steps(monkeypatch: pytest.MonkeyPatch, events: list[Any]) -> list[Any]:
    """The steps of a start after the marker check, recorded; the config load stops it (2)."""

    def migrate_legacy() -> None:
        events.append("migrate_legacy")

    def load_config(path: Path) -> NoReturn:
        events.append("load_config")
        raise ConfigError("stop")

    monkeypatch.setattr("zerknij.platform.current_platform", fake_platform)
    monkeypatch.setattr(cli, "_migrate_legacy", migrate_legacy)
    monkeypatch.setattr(cli, "load_config", load_config)
    return events


@pytest.mark.usefixtures("quiet_run")
def test_run_exits_0_when_marker_names_this_login(
    dirs: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    quit_marker.write(dirs.state, LOGIN)
    for name in ("_migrate_legacy", "_migrate_files", "load_config", "load_secrets"):
        monkeypatch.setattr(cli, name, refuse(name))
    monkeypatch.setattr(cli, "ensure_api_token", refuse("ensure_api_token"))
    monkeypatch.setattr("zerknij.platform.current_platform", refuse("current_platform"))
    monkeypatch.setattr("zerknij.app.run_daemon", refuse("run_daemon"))
    logins: list[str] = []

    def current_login() -> str:
        logins.append(LOGIN)
        return LOGIN

    with capture_logs() as logs:
        assert cli._run(current_login=current_login) == 0
    assert logins == [LOGIN]
    assert [entry["event"] for entry in logs] == ["quit_marker_skip"]
    assert quit_marker.read(dirs.state) == LOGIN  # it stays until the next login
    assert capsys.readouterr().err == ""
    assert not (dirs.config / "api_token").exists()


@pytest.mark.usefixtures("quiet_run")
def test_run_removes_marker_of_another_login_and_starts(
    dirs: SimpleNamespace, start_steps: list[Any]
) -> None:
    quit_marker.write(dirs.state, OTHER_LOGIN)
    with capture_logs() as logs:
        assert cli._run(current_login=lambda: LOGIN) == 2  # the start reached the config
    assert not dirs.marker.exists()
    assert start_steps == ["migrate_legacy", "load_config"]
    assert [entry["event"] for entry in logs] == ["quit_marker_removed"]


@pytest.mark.parametrize("content", [b"{", b"", b'{"login": 5}', b"[]"])
@pytest.mark.usefixtures("quiet_run")
def test_run_removes_malformed_marker_and_starts(
    dirs: SimpleNamespace, start_steps: list[Any], content: bytes
) -> None:
    dirs.marker.write_bytes(content)
    assert cli._run(current_login=refuse("current_login")) == 2
    assert not dirs.marker.exists()
    assert start_steps == ["migrate_legacy", "load_config"]


@pytest.mark.usefixtures("quiet_run")
def test_run_without_login_removes_marker(dirs: SimpleNamespace, start_steps: list[Any]) -> None:
    quit_marker.write(dirs.state, LOGIN)
    assert cli._run(current_login=lambda: None) == 2
    assert not dirs.marker.exists()
    assert start_steps == ["migrate_legacy", "load_config"]


@pytest.mark.usefixtures("quiet_run")
def test_run_without_marker_does_not_ask_for_the_login(
    dirs: SimpleNamespace, start_steps: list[Any]
) -> None:
    with capture_logs() as logs:
        assert cli._run(current_login=refuse("current_login")) == 2
    assert start_steps == ["migrate_legacy", "load_config"]
    assert logs == []


@pytest.mark.usefixtures("quiet_run")
def test_run_goes_on_when_the_marker_cannot_be_removed(
    dirs: SimpleNamespace, start_steps: list[Any]
) -> None:
    dirs.marker.mkdir()  # unreadable and not removable
    (dirs.marker / "x").write_text("x", encoding="utf-8")
    with capture_logs() as logs:
        assert cli._run(current_login=refuse("current_login")) == 2
    assert start_steps == ["migrate_legacy", "load_config"]
    assert [entry["event"] for entry in logs] == ["quit_marker_remove_failed"]


# --- ui and settings ---


def use_platform(
    monkeypatch: pytest.MonkeyPatch, events: list[Any], state_dir: Path, **kwargs: Any
) -> FakeService:
    service = FakeService(events, state_dir, **kwargs)
    platform = fake_platform(launcher=FakeLauncher(), service=service)
    monkeypatch.setattr("zerknij.platform.current_platform", lambda: platform)
    return service


def fake_waits(monkeypatch: pytest.MonkeyPatch, events: list[Any], *, up: bool = True) -> None:
    async def wait_api_up(url: str, token_file: Path, timeout_s: float) -> bool:
        events.append(("up", url, token_file, timeout_s))
        return up

    monkeypatch.setattr(bundle_commands, "wait_api_up", wait_api_up)


def fake_open_ui(monkeypatch: pytest.MonkeyPatch, events: list[Any]) -> None:
    async def open_ui(config: object, token: str, *, launcher: object) -> Path:
        events.append(("open_ui", token))
        return Path("start.html")

    monkeypatch.setattr("zerknij.ui_launch.open_ui", open_ui)


def write_config(dirs: SimpleNamespace, port: int = 18765) -> str:
    (dirs.config / "config.yaml").write_text(
        f"version: 2\napi:\n  listen: 127.0.0.1:{port}\n", encoding="utf-8"
    )
    return ensure_api_token(dirs.config / "api_token")


def test_ui_with_marker_starts_service_and_waits(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    token = write_config(dirs)
    quit_marker.write(dirs.state, LOGIN)
    use_platform(monkeypatch, events, dirs.state)
    fake_waits(monkeypatch, events)
    fake_open_ui(monkeypatch, events)
    assert cli.main(["ui"]) == 0
    assert events == [
        ("start", False),  # the marker is gone before the service starts
        ("up", "http://127.0.0.1:18765", dirs.config / "api_token", 20.0),
        ("open_ui", token),
    ]
    assert not dirs.marker.exists()
    assert capsys.readouterr().out == "Uruchomiono zadanie Zerknij\nOtwieram ekran w Chrome\n"


def test_ui_with_marker_timeout_message(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    write_config(dirs)
    quit_marker.write(dirs.state, LOGIN)
    use_platform(monkeypatch, events, dirs.state)
    fake_waits(monkeypatch, events, up=False)
    fake_open_ui(monkeypatch, events)
    log = tmp_path / "logs" / "zerknij.log"
    monkeypatch.setattr(paths, "log_file", lambda: log)
    assert cli.main(["ui"]) == 1
    message = f"Daemon nie odpowiada po 20 s; szczegóły w {log}"
    assert capsys.readouterr().err == f"{message}\n"
    assert bundle_commands.up_timeout_message() == message  # the message bundle-install gives
    assert [event[0] for event in events] == ["start", "up"]
    assert not dirs.marker.exists()


def test_ui_with_marker_start_error_exits_1(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(dirs)
    quit_marker.write(dirs.state, LOGIN)
    error = ServiceError("Harmonogram zadań: błąd 0x80070005")
    use_platform(monkeypatch, events, dirs.state, start_error=error)
    fake_waits(monkeypatch, events)
    fake_open_ui(monkeypatch, events)
    assert cli.main(["ui"]) == 1
    assert capsys.readouterr().err == "Harmonogram zadań: błąd 0x80070005\n"
    assert events == [("start", False)]


def test_ui_with_marker_without_service_installer_still_waits(
    dirs: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, events: list[Any]
) -> None:
    token = write_config(dirs)
    quit_marker.write(dirs.state, LOGIN)
    platform = fake_platform(launcher=FakeLauncher())
    monkeypatch.setattr("zerknij.platform.current_platform", lambda: platform)
    fake_waits(monkeypatch, events)
    fake_open_ui(monkeypatch, events)
    assert cli.main(["ui"]) == 0
    assert [event[0] for event in events] == ["up", "open_ui"]
    assert events[-1] == ("open_ui", token)
    assert not dirs.marker.exists()


def test_ui_with_unremovable_marker_exits_1(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(dirs)
    dirs.marker.mkdir()
    (dirs.marker / "x").write_text("x", encoding="utf-8")
    use_platform(monkeypatch, events, dirs.state)
    fake_waits(monkeypatch, events)
    fake_open_ui(monkeypatch, events)
    assert cli.main(["ui"]) == 1
    assert capsys.readouterr().err.startswith(f"Nie można usunąć {dirs.marker}: ")
    assert events == []


def test_ui_without_marker_unchanged(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    token = write_config(dirs)
    use_platform(monkeypatch, events, dirs.state)
    fake_waits(monkeypatch, events)
    fake_open_ui(monkeypatch, events)
    assert cli.main(["ui"]) == 0
    assert events == [("open_ui", token)]  # no start, no wait
    assert capsys.readouterr().out == "Otwieram ekran w Chrome\n"


async def test_settings_with_marker_starts_service_and_waits(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
    aiohttp_server: AiohttpServer,
) -> None:
    async def code(request: web.Request) -> web.Response:
        events.append(("code", request.headers.get("Authorization")))
        return web.json_response({"code": "kod-logowania"})

    app = web.Application()
    app.router.add_post(CODE_PATH, code)
    server = await aiohttp_server(app)
    token = write_config(dirs, server.port)
    quit_marker.write(dirs.state, LOGIN)
    use_platform(monkeypatch, events, dirs.state)
    fake_waits(monkeypatch, events)

    async def open_settings(config: object, login_code: str, *, launcher: object) -> Path:
        events.append(("open_settings", login_code))
        return Path("start.html")

    monkeypatch.setattr("zerknij.ui_launch.open_settings", open_settings)
    assert await cli._settings() == 0
    assert events == [
        ("start", False),
        ("up", f"http://127.0.0.1:{server.port}", dirs.config / "api_token", 20.0),
        ("code", f"Bearer {token}"),
        ("open_settings", "kod-logowania"),
    ]
    assert not dirs.marker.exists()
    out = capsys.readouterr().out
    assert out == "Uruchomiono zadanie Zerknij\nOtwieram panel ustawień w przeglądarce\n"


# --- install-service ---


@pytest.fixture
def executable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    from zerknij import service_unit

    path = tmp_path / "venv" / "zerknij"
    monkeypatch.setattr(service_unit, "daemon_executable", lambda: path)
    monkeypatch.setattr(cli, "_migrate_legacy", lambda: None)
    return path


@pytest.mark.usefixtures("executable")
def test_install_service_removes_marker_first(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    quit_marker.write(dirs.state, LOGIN)
    use_platform(monkeypatch, events, dirs.state)
    assert cli.main(["install-service"]) == 0
    assert events == [("install", False)]
    assert capsys.readouterr().out == "zainstalowano\n"
    assert cli.main(["install-service"]) == 0  # without a marker as well


@pytest.mark.usefixtures("executable")
def test_install_service_stops_when_marker_cannot_be_removed(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    dirs.marker.mkdir()
    (dirs.marker / "x").write_text("x", encoding="utf-8")
    use_platform(monkeypatch, events, dirs.state)
    assert cli.main(["install-service"]) == 1
    assert capsys.readouterr().err.startswith(f"Nie można usunąć {dirs.marker}: ")
    assert events == []
