"""`doctor` lines of the Codex module: the program, the limits and the Codex daemon."""

import json
import socket
from pathlib import Path

from tests.helpers.fake_codex import VERSION, fake_codex_command
from tests.helpers.fake_codex_daemon import FakeCodexDaemon, short_codex_home
from zerknij.core.checks import Check
from zerknij.modules.codex.appserver import NOT_FOUND, NOT_LOGGED_IN
from zerknij.modules.codex.checks import codex_checks
from zerknij.modules.codex.config import CodexConfig

CLIENT_URL = "http://127.0.0.1:8765"
NO_DAEMON = Check("codex: demon", True, "brak gniazda (Codex w tle nie działa)")


async def run(config: CodexConfig) -> list[Check]:
    found: list[Check] = []
    for check in codex_checks(config, client_url=CLIENT_URL):
        found += await check()
    return found


async def test_program_and_limits_ok() -> None:
    checks = await run(CodexConfig(codex_command=fake_codex_command("success")))
    assert checks == [
        Check("codex: program", True, VERSION),
        Check("codex: limity", True, "5h: 12% (reset 16:07), tydzień: 0% (reset pn 11:47)"),
        NO_DAEMON,
    ]


async def test_weekly_only_shows_a_dash_for_five_hours() -> None:
    checks = await run(CodexConfig(codex_command=fake_codex_command("weekly_only")))
    assert checks[1] == Check(
        "codex: limity", True, "5h: — (reset —), tydzień: 0% (reset pn 11:47)"
    )


async def test_limits_error_has_the_source_message() -> None:
    checks = await run(CodexConfig(codex_command=fake_codex_command("not_logged_in")))
    assert checks[0].ok is True
    assert checks[1] == Check("codex: limity", False, NOT_LOGGED_IN)


async def test_program_missing(tmp_path: Path) -> None:
    checks = await run(CodexConfig(codex_command=[str(tmp_path / "brak-codex")]))
    assert checks == [
        Check("codex: program", False, NOT_FOUND),
        Check("codex: limity", False, NOT_FOUND),
        NO_DAEMON,
    ]


async def test_limits_use_the_configured_codex_home(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    home = tmp_path / "moj-codex"
    command = fake_codex_command("success", "--record", str(record))
    await run(CodexConfig(codex_command=command, codex_home=home))
    lines = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
    (app_server,) = [line for line in lines if line.get("argv") == ["app-server"]]
    assert app_server["codex_home"] == str(home)


async def test_daemon_connected() -> None:
    with short_codex_home() as home:
        config = CodexConfig(codex_command=fake_codex_command("success"), codex_home=home)
        async with FakeCodexDaemon(home) as fake:
            checks = await run(config)
        assert checks[-1] == Check("codex: demon", True, "połączono")
        assert [message.get("method") for message in fake.received] == [
            "initialize",
            "initialized",
        ]


async def test_daemon_socket_missing_is_information(tmp_path: Path) -> None:
    config = CodexConfig(codex_command=fake_codex_command("success"), codex_home=tmp_path)
    checks = await run(config)
    assert checks[-1] == NO_DAEMON


async def test_daemon_not_answering() -> None:
    with short_codex_home() as home:
        config = CodexConfig(codex_command=fake_codex_command("success"), codex_home=home)
        path = home / "app-server-control" / "app-server-control.sock"
        path.parent.mkdir()
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(path))  # left by a daemon that is gone: connections are refused
            checks = await run(config)
    assert checks[-1] == Check(
        "codex: demon", False, "gniazdo nie odpowiada (ConnectionRefusedError)"
    )
