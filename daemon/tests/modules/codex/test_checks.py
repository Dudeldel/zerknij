"""`doctor` lines of the Codex module: program, limits, hooks, hook trust and the daemon."""

import json
import shutil
import socket
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.fake_codex import VERSION, fake_codex_command
from tests.helpers.fake_codex_daemon import FakeCodexDaemon, short_codex_home
from zerknij import paths
from zerknij.core.checks import Check
from zerknij.modules.codex import hooks
from zerknij.modules.codex.appserver import (
    BAD_RESPONSE,
    NOT_FOUND,
    NOT_LOGGED_IN,
    app_server_error,
)
from zerknij.modules.codex.checks import (
    DAEMON_SKIPPED,
    HOOKS_HINT,
    TRUST_HINT,
    check_codex_hook_trust,
    check_codex_hooks,
    codex_checks,
    trust_check,
)
from zerknij.modules.codex.config import CodexConfig
from zerknij.platform.sockets import unix_socket_clients

CLIENT_URL = "http://127.0.0.1:8765"
# The daemon line of a config whose Codex home has no daemon socket, on this system.
NO_DAEMON = (
    Check("codex: demon", True, "brak gniazda (Codex w tle nie działa)")
    if unix_socket_clients()
    else Check("codex: demon", True, DAEMON_SKIPPED)
)


async def run(config: CodexConfig) -> list[Check]:
    found: list[Check] = []
    for check in codex_checks(config, client_url=CLIENT_URL):
        found += await check()
    return found


async def test_program_and_limits_ok() -> None:
    checks = await run(CodexConfig(codex_command=fake_codex_command("success")))
    assert checks[:2] == [
        Check("codex: program", True, VERSION),
        Check("codex: limity", True, "5h: 12% (reset 16:07), tydzień: 0% (reset pn 11:47)"),
    ]
    assert checks[-1] == NO_DAEMON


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
    assert checks[:2] == [
        Check("codex: program", False, NOT_FOUND),
        Check("codex: limity", False, NOT_FOUND),
    ]
    assert checks[3:] == [Check("codex: zaufanie hooków", False, NOT_FOUND), NO_DAEMON]


async def test_limits_use_the_configured_codex_home(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    home = tmp_path / "moj-codex"
    command = fake_codex_command("success", "--record", str(record))
    await run(CodexConfig(codex_command=command, codex_home=home))
    lines = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
    app_servers = [line for line in lines if line.get("argv") == ["app-server"]]
    assert len(app_servers) == 2  # the limits and the hook trust
    assert all(line["codex_home"] == str(home) for line in app_servers)


@pytest.mark.linux_only  # a Unix socket; no watcher on Windows (W15, LX2)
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


@pytest.mark.linux_only  # a Unix socket
async def test_daemon_socket_missing_is_information(tmp_path: Path) -> None:
    config = CodexConfig(codex_command=fake_codex_command("success"), codex_home=tmp_path)
    checks = await run(config)
    assert checks[-1] == NO_DAEMON


@pytest.mark.linux_only  # a Unix socket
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


async def test_daemon_skipped_without_unix_socket_clients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without Unix socket clients (Windows, W15's LX2) the line says so and probes nothing,
    even with a socket file in place."""
    monkeypatch.setattr("zerknij.modules.codex.checks.unix_socket_clients", lambda: False)
    socket_file = tmp_path / "app-server-control" / "app-server-control.sock"
    socket_file.parent.mkdir()
    socket_file.write_bytes(b"")
    config = CodexConfig(codex_command=fake_codex_command("success"), codex_home=tmp_path)
    checks = await run(config)
    assert checks[-1] == Check("codex: demon", True, "pominięto: na tym systemie tylko hooki")


# --- hooks ---


def script() -> Path:
    return paths.codex_hook_script().absolute()


def install_hooks(client_url: str = CLIENT_URL) -> None:
    hooks.install(
        hooks.hooks_file(paths.codex_home()),
        script(),
        token_file=paths.api_token_file().absolute(),
        url=hooks.hook_url(client_url),
        now=datetime(2026, 10, 19, 12, 0),
    )


@pytest.fixture
def with_curl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")


def stale_script() -> Check:
    return Check("codex: hooki", False, f"skrypt {script()} nieaktualny {HOOKS_HINT}")


ALL_EVENTS = (
    "SessionStart, UserPromptSubmit, PermissionRequest, PostToolUse, Stop, Interrupt, SessionEnd"
)


@pytest.mark.usefixtures("with_curl")
def test_hooks_after_install() -> None:
    install_hooks()
    assert check_codex_hooks(CodexConfig(), CLIENT_URL) == Check(
        "codex: hooki", True, f"7 hooków, skrypt {script()}"
    )


@pytest.mark.usefixtures("with_curl")
def test_hooks_without_the_file() -> None:
    assert check_codex_hooks(CodexConfig(), CLIENT_URL) == Check(
        "codex: hooki", False, f"brak hooków: {ALL_EVENTS} {HOOKS_HINT}"
    )
    assert HOOKS_HINT == "(zerknij codex-hooks install)"
    assert not paths.codex_home().exists()
    assert not script().exists()


@pytest.mark.usefixtures("with_curl")
def test_hooks_missing_some_events() -> None:
    install_hooks()
    hooks_file = hooks.hooks_file(paths.codex_home())
    document = json.loads(hooks_file.read_text(encoding="utf-8"))
    del document["hooks"]["Stop"]
    del document["hooks"]["Interrupt"]
    hooks_file.write_text(json.dumps(document), encoding="utf-8")
    assert check_codex_hooks(CodexConfig(), CLIENT_URL) == Check(
        "codex: hooki", False, f"brak hooków: Stop, Interrupt {HOOKS_HINT}"
    )


@pytest.mark.usefixtures("with_curl")
def test_hooks_read_the_configured_codex_home(tmp_path: Path) -> None:
    install_hooks()
    other = CodexConfig(codex_home=tmp_path / "inny-codex")
    assert check_codex_hooks(other, CLIENT_URL).detail == f"brak hooków: {ALL_EVENTS} {HOOKS_HINT}"


@pytest.mark.usefixtures("with_curl")
@pytest.mark.parametrize(
    "change", [pytest.param("mode", marks=pytest.mark.linux_only), "content", "missing"]
)
def test_hooks_stale_script(change: str) -> None:
    install_hooks()
    if change == "mode":
        script().chmod(0o755)
    elif change == "content":
        script().write_text(script().read_text(encoding="utf-8") + "# zmiana\n", encoding="utf-8")
    else:
        script().unlink()
    assert check_codex_hooks(CodexConfig(), CLIENT_URL) == stale_script()


@pytest.mark.usefixtures("with_curl")
def test_hooks_script_for_another_api_address() -> None:
    install_hooks()
    assert check_codex_hooks(CodexConfig(), "http://127.0.0.1:9999") == stale_script()


@pytest.mark.usefixtures("with_curl")
def test_hooks_bad_json() -> None:
    hooks_file = hooks.hooks_file(paths.codex_home())
    hooks_file.parent.mkdir(parents=True)
    hooks_file.write_text('{"hooks": ', encoding="utf-8")
    assert check_codex_hooks(CodexConfig(), CLIENT_URL) == Check(
        "codex: hooki",
        False,
        f"{hooks_file}: niepoprawny JSON (linia 1, kolumna 11); plik bez zmian",
    )
    assert hooks_file.read_text(encoding="utf-8") == '{"hooks": '


@pytest.mark.linux_only  # the sh script needs curl; Windows: test_hooks_need_no_program
def test_hooks_without_curl(monkeypatch: pytest.MonkeyPatch) -> None:
    install_hooks()
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert check_codex_hooks(CodexConfig(), CLIENT_URL) == Check(
        "codex: hooki", False, "brak curl w PATH"
    )


@pytest.mark.windows_only
def test_hooks_need_no_program(monkeypatch: pytest.MonkeyPatch) -> None:
    """The PowerShell script needs nothing on `PATH` (`powershell.exe` is part of Windows)."""
    install_hooks()
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert check_codex_hooks(CodexConfig(), CLIENT_URL) == Check(
        "codex: hooki", True, f"7 hooków, skrypt {script()}"
    )


# --- hook trust ---


def trust_config(scenario: str, *options: str) -> CodexConfig:
    return CodexConfig(
        codex_command=fake_codex_command(scenario, "--hook-script", str(script()), *options)
    )


async def test_trust_trusted() -> None:
    check = await check_codex_hook_trust(trust_config("hooks_trusted"))
    assert check == Check("codex: zaufanie hooków", True, "zaufane (7)")


async def test_trust_untrusted() -> None:
    check = await check_codex_hook_trust(trust_config("hooks_untrusted"))
    assert TRUST_HINT == "uruchom codex, wpisz /hooks i zaakceptuj"
    assert check == Check(
        "codex: zaufanie hooków", False, f"niezaufane: {ALL_EVENTS}; {TRUST_HINT}"
    )


async def test_trust_modified() -> None:
    check = await check_codex_hook_trust(trust_config("hooks_modified"))
    assert check == Check(
        "codex: zaufanie hooków",
        False,
        f"zmienione od zaufania: Interrupt, SessionEnd; {TRUST_HINT}",
    )


async def test_trust_missing() -> None:
    check = await check_codex_hook_trust(trust_config("hooks_missing"))
    assert check == Check(
        "codex: zaufanie hooków", False, f"Codex nie widzi hooków Zerknij {HOOKS_HINT}"
    )


async def test_trust_ignores_other_scripts() -> None:
    # The recorded probe hooks are trusted, but they are not zerknij's.
    config = CodexConfig(codex_command=fake_codex_command("hooks_trusted"))
    check = await check_codex_hook_trust(config)
    assert check == Check(
        "codex: zaufanie hooków", False, f"Codex nie widzi hooków Zerknij {HOOKS_HINT}"
    )


async def test_trust_app_server_error_is_the_client_message() -> None:
    check = await check_codex_hook_trust(trust_config("other_error"))
    assert check == Check("codex: zaufanie hooków", False, app_server_error(-32603))


async def test_trust_asks_for_user_hooks_with_the_configured_codex_home(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    home = tmp_path / "moj-codex"
    command = fake_codex_command(
        "hooks_trusted", "--hook-script", str(script()), "--record", str(record)
    )
    await check_codex_hook_trust(CodexConfig(codex_command=command, codex_home=home))
    lines = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
    assert lines[0] == {"argv": ["app-server"], "codex_home": str(home)}
    request = lines[-1]["msg"]
    assert request["method"] == "hooks/list"
    assert request["params"] == {"cwds": [str(Path("/"))]}


def listed(event: str, status: str, command: str | None = None) -> dict[str, Any]:
    camel = event[0].lower() + event[1:]
    return {
        "eventName": camel,
        "handlerType": "command",
        "command": command if command is not None else hooks.hook_command(script(), event),
        "trustStatus": status,
    }


def all_trusted() -> list[dict[str, Any]]:
    return [listed(event, "trusted") for event in hooks.HOOK_EVENTS]


def test_trust_with_some_hooks_missing() -> None:
    result = {"data": [{"cwd": "/", "hooks": all_trusted()[:-1]}]}
    assert trust_check(result, script()) == Check(
        "codex: zaufanie hooków", False, f"Codex nie widzi hooków Zerknij {HOOKS_HINT}"
    )


def test_trust_reports_untrusted_and_modified_together() -> None:
    entries = [
        listed(event, {"Stop": "untrusted", "SessionEnd": "modified"}.get(event, "trusted"))
        for event in hooks.HOOK_EVENTS
    ]
    assert trust_check({"data": [{"hooks": entries}]}, script()) == Check(
        "codex: zaufanie hooków",
        False,
        f"niezaufane: Stop; zmienione od zaufania: SessionEnd; {TRUST_HINT}",
    )


def test_trust_counts_an_unknown_status_as_untrusted() -> None:
    entries = [*all_trusted()[:-1], listed("SessionEnd", "nowy-status")]
    check = trust_check({"data": [{"hooks": entries}]}, script())
    assert check.detail == f"niezaufane: SessionEnd; {TRUST_HINT}"


def test_trust_counts_managed_as_trusted() -> None:
    entries = [*all_trusted()[:-1], listed("SessionEnd", "managed")]
    check = trust_check({"data": [{"hooks": entries}]}, script())
    assert check == Check("codex: zaufanie hooków", True, "zaufane (7)")


def test_trust_takes_the_worst_status_of_repeated_hooks() -> None:
    data = [{"hooks": all_trusted()}, {"hooks": [listed("Stop", "modified")]}]
    check = trust_check({"data": data}, script())
    assert check.detail == f"zmienione od zaufania: Stop; {TRUST_HINT}"


def test_trust_ignores_hooks_under_another_event_or_handler() -> None:
    foreign = [
        {**listed("Stop", "untrusted"), "eventName": "sessionStart"},
        {**listed("Stop", "untrusted"), "handlerType": "prompt"},
        "nie-obiekt",
        {"eventName": 1, "command": None},
    ]
    check = trust_check({"data": [{"hooks": [*all_trusted(), *foreign]}]}, script())
    assert check == Check("codex: zaufanie hooków", True, "zaufane (7)")


@pytest.mark.parametrize(
    "result",
    [
        {},
        {"data": None},
        {"data": [{"hooks": None}]},
        {"data": {"hooks": []}},
        {"data": [{"hooks": []}, "x"]},
    ],
)
def test_trust_unexpected_shape(result: dict[str, Any]) -> None:
    assert trust_check(result, script()) == Check("codex: zaufanie hooków", False, BAD_RESPONSE)


@pytest.mark.usefixtures("with_curl")
async def test_module_checks_in_order() -> None:
    install_hooks()
    checks = await run(trust_config("hooks_trusted"))
    assert [check.name for check in checks] == [
        "codex: program",
        "codex: limity",
        "codex: hooki",
        "codex: zaufanie hooków",
        "codex: demon",
    ]
    # The daemon line's outcomes are in the `test_daemon_*` tests (`tmp_path` is too long for a
    # socket path).
    assert checks[2:4] == [
        Check("codex: hooki", True, f"7 hooków, skrypt {script()}"),
        Check("codex: zaufanie hooków", True, "zaufane (7)"),
    ]
