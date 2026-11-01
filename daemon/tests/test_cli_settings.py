"""`zerknij settings`: a login code from the daemon, a private start page, the browser (plan S9)."""

import json
import os
import socket
import stat
from collections.abc import Iterator, Sequence
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import aiohttp
import pytest
from structlog.testing import capture_logs

from tests.test_app import NO_BUS, TOKEN, make_daemon
from tests.test_cli import run_cli, use_daemon
from zerknij.cli import build_parser, main
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.settings.access import PANEL_UNAVAILABLE_MESSAGE, cookie_name
from zerknij.ui_launch import SETTINGS_START_FILE

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


@pytest.fixture
def quiet_logs() -> Iterator[None]:
    with capture_logs():
        yield


@pytest.fixture
def launches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[list[str]]:
    """A recording `LinuxLauncher.launch` and a state directory in `tmp_path`."""
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    calls: list[list[str]] = []

    async def fake_launch(self: LinuxLauncher, argv: Sequence[str], **kwargs: object) -> None:
        assert kwargs in ({}, {"env": None, "login_shell": False})
        calls.append(list(argv))

    monkeypatch.setattr(LinuxLauncher, "launch", fake_launch)
    return calls


def start_page_url(start: Path) -> str:
    text = start.read_text(encoding="utf-8")
    assert text.startswith("<script>location.replace(") and text.endswith(")</script>\n")
    url: str = json.loads(
        text.removeprefix("<script>location.replace(").removesuffix(")</script>\n")
    )
    return url


def test_parser_knows_settings_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert build_parser().parse_args(["settings"]).command == "settings"
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--help"])
    assert "otwórz panel ustawień w przeglądarce" in capsys.readouterr().out


@pytest.mark.usefixtures("quiet_logs")
async def test_writes_private_start_page_and_launches_browser(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    launches: list[list[str]],
) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", state_dir=tmp_path / "daemon-state")
    await daemon.start()
    try:
        port = daemon.server.bound_port
        use_daemon(monkeypatch, tmp_path, port)
        assert await run_cli("settings") == 0
        assert capsys.readouterr().out == "Otwieram panel ustawień w przeglądarce\n"
        start = tmp_path / "state" / SETTINGS_START_FILE
        assert stat.S_IMODE(start.stat().st_mode) == 0o600
        assert sorted(os.listdir(start.parent)) == [SETTINGS_START_FILE]
        # A normal window of the browser `zerknij ui` uses, with the file's address only.
        assert launches == [["google-chrome", start.as_uri()]]
        url = urlsplit(start_page_url(start))
        assert (url.scheme, url.netloc, url.path) == (
            "http",
            f"127.0.0.1:{port}",
            "/settings/login",
        )
        code = parse_qs(url.query)["code"][0]
        assert TOKEN not in start.read_text(encoding="utf-8")
        # The code in the page is a live one: the daemon swaps it for the cookie once.
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as http:
            login = f"http://127.0.0.1:{port}/settings/login?code={code}"
            async with http.get(login, allow_redirects=False) as response:
                assert response.status == 200
                assert cookie_name(port) in response.headers["Set-Cookie"]
            async with http.get(login, allow_redirects=False) as response:
                assert response.status == 403
    finally:
        await daemon.stop()


@pytest.mark.usefixtures("quiet_logs")
async def test_code_not_in_argv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    launches: list[list[str]],
) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", state_dir=tmp_path / "daemon-state")
    await daemon.start()
    try:
        use_daemon(monkeypatch, tmp_path, daemon.server.bound_port)
        assert await run_cli("settings") == 0
    finally:
        await daemon.stop()
    start = tmp_path / "state" / SETTINGS_START_FILE
    code = parse_qs(urlsplit(start_page_url(start)).query)["code"][0]
    assert len(code) >= 43
    argv = " ".join(launches[0])
    assert code not in argv and "code=" not in argv and "settings/login" not in argv
    assert TOKEN not in argv
    assert code not in capsys.readouterr().out


def test_daemon_down_message(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    launches: list[list[str]],
) -> None:
    with socket.socket() as closed:  # bound, never listening: the connection is refused
        closed.bind(("127.0.0.1", 0))
        use_daemon(monkeypatch, tmp_path, closed.getsockname()[1])
        assert main(["settings"]) == 1
    assert capsys.readouterr().err.startswith("Daemon nie odpowiada: ")
    assert launches == []
    assert not (tmp_path / "state" / SETTINGS_START_FILE).exists()


def test_missing_token_file_message(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    launches: list[list[str]],
) -> None:
    use_daemon(monkeypatch, tmp_path, 8765)
    (tmp_path / "config" / "api_token").unlink()
    assert main(["settings"]) == 1
    assert "czy daemon był uruchomiony?" in capsys.readouterr().err
    assert launches == []


@pytest.mark.usefixtures("quiet_logs")
async def test_wrong_token_is_reported_as_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    launches: list[list[str]],
) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", state_dir=tmp_path / "daemon-state")
    await daemon.start()
    try:
        use_daemon(monkeypatch, tmp_path, daemon.server.bound_port, token="w" * 40)
        assert await run_cli("settings") == 1
    finally:
        await daemon.stop()
    err = capsys.readouterr().err
    assert err.startswith("Daemon odrzucił token z ") and "w" * 40 not in err
    assert launches == []


@pytest.mark.parametrize("listen", ["[::1]:8765", "localhost:8765", "127.0.0.2:8765"])
def test_other_listen_message(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    launches: list[list[str]],
    listen: str,
) -> None:
    use_daemon(monkeypatch, tmp_path, 8765)
    (tmp_path / "config" / "config.yaml").write_text(
        f"api:\n  listen: {json.dumps(listen)}\n", encoding="utf-8"
    )
    assert main(["settings"]) == 1
    assert capsys.readouterr().err == PANEL_UNAVAILABLE_MESSAGE + "\n"
    assert PANEL_UNAVAILABLE_MESSAGE == "Panel ustawień wymaga api.listen na 127.0.0.1 albo 0.0.0.0"
    assert launches == []


@pytest.mark.usefixtures("quiet_logs")
async def test_daemon_on_other_listen_answers_with_the_message(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    launches: list[list[str]],
) -> None:
    # The config file says 127.0.0.1, the running daemon was started on another address.
    daemon = make_daemon(
        NO_BUS, tmp_path / "state.db", listen="127.0.0.2:0", state_dir=tmp_path / "daemon-state"
    )
    await daemon.start()
    try:
        port = daemon.server.bound_port
        use_daemon(monkeypatch, tmp_path, port)
        monkeypatch.setattr(
            "zerknij.config.ApiConfig.client_url", property(lambda self: f"http://127.0.0.2:{port}")
        )
        assert await run_cli("settings") == 1
    finally:
        await daemon.stop()
    assert capsys.readouterr().err == PANEL_UNAVAILABLE_MESSAGE + "\n"
    assert launches == []


def test_settings_with_broken_config_exits_1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    launches: list[list[str]],
) -> None:
    use_daemon(monkeypatch, tmp_path, 8765)
    (tmp_path / "config" / "config.yaml").write_text("api: {zly: 1}\n", encoding="utf-8")
    assert main(["settings"]) == 1
    assert "błędy konfiguracji" in capsys.readouterr().err
    assert launches == []
