import argparse
import asyncio
import dataclasses
import json
import logging
import shlex
import socket
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
import structlog

from tests.helpers.fake_dbus import export_desktop
from tests.helpers.platform import fake_platform
from tests.helpers.sample_modules import sample_module
from tests.helpers.wait import wait_until
from tests.test_app import NO_BUS, TOKEN, make_daemon, topic_order
from zerknij import cli, paths
from zerknij.app import ModuleStartupError, StartupError
from zerknij.cli import build_parser, main
from zerknij.core.checks import Check
from zerknij.core.modules import CommandContext, CommandSpec, Module, ModuleConfigError
from zerknij.logging_setup import SecretMasker
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.claude.hooks import HOOK_EVENTS
from zerknij.modules.claude.routes import HOOK_PATH
from zerknij.modules.codex.hooks import HOOK_EVENTS as CODEX_HOOK_EVENTS
from zerknij.modules.codex.routes import HOOK_PATH as CODEX_HOOK_PATH
from zerknij.modules.google import GOOGLE_SECTION
from zerknij.platform import paths as platform_paths
from zerknij.platform.launcher import LaunchError
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.ui_launch import MISSING_UI_MESSAGE, UI_START_FILE

pytestmark = pytest.mark.linux_only


def test_parser_knows_all_commands() -> None:
    parser = build_parser()
    assert parser.parse_args(["watch", "clock", "session"]).topics == ["clock", "session"]
    action = parser.parse_args(["action", "source.refresh", '{"topic": "weather"}'])
    assert (action.name, action.params) == ("source.refresh", '{"topic": "weather"}')
    for command in ("run", "state", "schema", "doctor", "install-service"):
        assert parser.parse_args([command]).command == command
    for operation in ("install", "uninstall"):
        hooks = parser.parse_args(["claude-hooks", operation])
        assert (hooks.command, hooks.operation) == ("claude-hooks", operation)
    with pytest.raises(SystemExit):
        parser.parse_args(["claude-hooks"])


def module_with_commands(id: str, *commands: CommandSpec) -> Module[Any, Any]:
    return dataclasses.replace(sample_module(id), commands=commands)


def greet_command(runs: list[argparse.Namespace]) -> CommandSpec:
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("who")
        parser.add_argument("--loud", action="store_true")

    def run(args: argparse.Namespace, ctx: CommandContext) -> int:
        assert isinstance(ctx, CommandContext)
        runs.append(args)
        return 3

    return CommandSpec("greet", "przywitaj się", configure, run)


def test_module_command_is_parsed_and_dispatched() -> None:
    runs: list[argparse.Namespace] = []
    module = module_with_commands("sample", greet_command(runs))
    args = build_parser(modules=[module]).parse_args(["greet", "Ala", "--loud"])
    assert (args.command, args.who, args.loud) == ("greet", "Ala", True)
    assert main(["greet", "Ola"], modules=[module]) == 3
    (dispatched,) = runs
    assert (dispatched.who, dispatched.loud) == ("Ola", False)


def test_module_command_without_its_arguments_is_a_usage_error() -> None:
    module = module_with_commands("sample", greet_command([]))
    with pytest.raises(SystemExit):
        build_parser(modules=[module]).parse_args(["greet"])


@pytest.mark.parametrize("name", ["doctor", "claude-hooks", "greet"])
def test_module_command_name_clash_raises(name: str) -> None:
    clashing = dataclasses.replace(greet_command([]), name=name)
    first = module_with_commands("first", greet_command([]))
    second = module_with_commands("second", clashing)
    # `claude-hooks` is the Claude module's command.
    with pytest.raises(ValueError, match=name):
        build_parser(modules=[*BUILTIN_MODULES, first, second])


def test_module_command_with_parent_goes_under_that_group() -> None:
    runs: list[argparse.Namespace] = []
    login = dataclasses.replace(greet_command(runs), name="sample", parent="auth")
    module = module_with_commands("sample", login)
    parser = build_parser(modules=[*BUILTIN_MODULES, module])
    args = parser.parse_args(["auth", "sample", "Ala"])
    assert (args.command, args.who) == ("auth", "Ala")
    assert main(["auth", "sample", "Ola"], modules=[*BUILTIN_MODULES, module]) == 3
    assert [run.who for run in runs] == ["Ola"]
    with pytest.raises(SystemExit):
        parser.parse_args(["sample", "Ala"])
    google = parser.parse_args(["auth", "google", "--account", "work"])
    assert google.account == "work"


def test_parent_group_is_created_on_demand_with_the_auth_help(
    capsys: pytest.CaptureFixture[str],
) -> None:
    login = dataclasses.replace(greet_command([]), name="sample", parent="auth")
    parser = argparse.ArgumentParser(prog="zerknij")
    sub = parser.add_subparsers(dest="command", required=True)
    cli.add_module_commands(sub, [module_with_commands("sample", login)])
    assert parser.parse_args(["auth", "sample", "Ala"]).who == "Ala"
    parser.print_help()
    assert "logowanie do usług zewnętrznych" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "parent"), [("google", "auth"), ("x", "doctor"), ("x", "nowhere")]
)
def test_module_command_parent_clash_or_unknown_raises(name: str, parent: str) -> None:
    command = dataclasses.replace(greet_command([]), name=name, parent=parent)
    with pytest.raises(ValueError, match=name if parent == "auth" else parent):
        build_parser(modules=[*BUILTIN_MODULES, module_with_commands("sample", command)])


def test_two_modules_under_one_parent_clash() -> None:
    command = dataclasses.replace(greet_command([]), parent="auth")
    with pytest.raises(ValueError, match="greet"):
        build_parser(
            modules=[module_with_commands("a", command), module_with_commands("b", command)]
        )


def test_install_service_help_names_no_init_system(capsys: pytest.CaptureFixture[str]) -> None:
    build_parser().print_help()
    assert "zainstaluj i uruchom usługę daemona" in " ".join(capsys.readouterr().out.split())


def test_schema_command_prints_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["schema"]) == 0
    assert '"title": "Zerknij protocol"' in capsys.readouterr().out


def test_doctor_configures_masked_logging_at_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    # Without this structlog prints INFO logs between doctor results, unmasked secrets included.
    from zerknij import cli, doctor

    calls: list[str] = []
    monkeypatch.setattr(cli, "configure_logging", calls.append)

    async def no_checks(**_: object) -> list[Check]:
        return []

    monkeypatch.setattr(doctor, "run_checks", no_checks)
    assert main(["doctor"]) == 0
    assert calls == ["WARNING"]


def test_run_with_missing_config_exits_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path))
    assert main(["run"]) == 2
    assert "Brak pliku konfiguracji" in capsys.readouterr().err


def test_startup_error_reaches_the_log_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_dir, state_dir = tmp_path / "config", tmp_path / "state"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text("api: [niepoprawne\n", encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(state_dir))
    monkeypatch.setattr(platform_paths, "uses_journal", lambda: False)
    root = logging.getLogger()
    handlers = list(root.handlers)
    level = root.level
    try:
        assert main(["run"]) == 2
    finally:
        structlog.reset_defaults()
        for handler in [h for h in root.handlers if h not in handlers]:
            root.removeHandler(handler)
            handler.close()
        root.setLevel(level)
    err = capsys.readouterr().err.strip()
    assert err
    lines = [
        json.loads(line)
        for line in (state_dir / "logs" / "zerknij.log").read_text(encoding="utf-8").splitlines()
    ]
    (failed,) = [line for line in lines if line["event"] == "startup_failed"]
    assert failed["error"] == err
    assert failed["level"] == "error"


def test_state_without_token_file_explains(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path))
    assert main(["state"]) == 1
    assert "czy daemon był uruchomiony" in capsys.readouterr().err


def test_run_reports_startup_error_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text("api:\n  listen: 127.0.0.1:8765\n", encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    message = "Nie można uruchomić API na 127.0.0.1:8765: Address already in use"

    async def failing_run_daemon(*args: object, **kwargs: object) -> None:
        raise StartupError(message)

    monkeypatch.setattr("zerknij.app.run_daemon", failing_run_daemon)
    # No global side effects: neither logging configuration nor an entry in the global masker.
    monkeypatch.setattr("zerknij.cli.configure_logging", lambda level, *, log_file=None: None)
    monkeypatch.setattr("zerknij.cli.masker", SecretMasker())
    assert main(["run"]) == 1
    assert message in capsys.readouterr().err


def test_run_executes_itself_again_after_a_panel_save(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text("api:\n  listen: 127.0.0.1:8765\n", encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    runs: list[bool] = [True, False]

    async def run_daemon(*args: object, **kwargs: object) -> bool:
        return runs.pop(0)

    class Reexec(Exception):
        pass

    def reexec() -> None:
        raise Reexec

    monkeypatch.setattr("zerknij.app.run_daemon", run_daemon)
    monkeypatch.setattr("zerknij.platform.processes.reexec", reexec)
    monkeypatch.setattr("zerknij.cli.configure_logging", lambda level: None)
    monkeypatch.setattr("zerknij.cli.masker", SecretMasker())
    # A run that a save restarted executes the command again; a run that just stops does not.
    with pytest.raises(Reexec):
        main(["run"])
    assert main(["run"]) == 0


def test_run_reports_module_config_error_and_exits_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text("api:\n  listen: 127.0.0.1:8765\n", encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    message = "Zły adres w sekcji sample"

    async def failing_run_daemon(*args: object, **kwargs: object) -> None:
        raise ModuleStartupError(message)

    monkeypatch.setattr("zerknij.app.run_daemon", failing_run_daemon)
    monkeypatch.setattr("zerknij.cli.configure_logging", lambda level, *, log_file=None: None)
    monkeypatch.setattr("zerknij.cli.masker", SecretMasker())
    assert main(["run"]) == 2
    assert message in capsys.readouterr().err


def use_daemon(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, port: int, token: str = TOKEN
) -> None:
    """Config and CLI client token for the daemon on `port`."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text(f"api:\n  listen: 127.0.0.1:{port}\n", encoding="utf-8")
    token_file = config_dir / "api_token"
    token_file.write_text(token + "\n", encoding="ascii")
    token_file.chmod(0o600)
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))


@pytest.fixture
def quiet_logs() -> Iterator[None]:
    """Daemon logs (default structlog writes to stdout) do not mix with CLI output."""
    with structlog.testing.capture_logs():
        yield


async def run_cli(*argv: str) -> int:
    """`main` calls asyncio.run, so it runs in a thread beside the test loop running the daemon."""
    return await asyncio.to_thread(main, list(argv))


@pytest.mark.usefixtures("quiet_logs")
async def test_state_and_action_against_locked_daemon(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")  # no buses: `unknown`, i.e. locked
    await daemon.start()
    try:
        use_daemon(monkeypatch, tmp_path, daemon.server.bound_port)
        assert await run_cli("state", "session") == 0
        assert json.loads(capsys.readouterr().out)["data"]["state"] == "unknown"
        assert await run_cli("state", "nope") == 1
        out, err = capsys.readouterr()
        assert out == ""
        assert err == f"Nieznany temat 'nope'; dostępne: {', '.join(topic_order())}\n"
        # HTTP 423: the result still goes to stdout, because the M1 checklist checks it in a file.
        assert await run_cli("action", "source.refresh", '{"topic": "weather"}') == 1
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "locked"
    finally:
        await daemon.stop()


@pytest.mark.usefixtures("quiet_logs")
async def test_rejected_token_is_not_reported_as_daemon_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    await daemon.start()
    try:
        use_daemon(monkeypatch, tmp_path, daemon.server.bound_port, token="w" * 40)
        for argv in (["state"], ["action", "source.refresh"], ["watch"]):
            assert await run_cli(*argv) == 1
            err = capsys.readouterr().err
            assert err.startswith("Daemon odrzucił token z "), (argv, err)
            assert "w" * 40 not in err
    finally:
        await daemon.stop()


def test_action_with_invalid_params_json_explains(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path))
    assert main(["action", "source.refresh", "{topic: weather}"]) == 1
    assert capsys.readouterr().err.startswith("Parametry akcji nie są poprawnym JSON-em: ")


async def test_state_does_not_hang_on_silent_daemon(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "STATE_TIMEOUT_S", 0.2)
    with socket.socket() as silent:  # accepts the connection (`listen` queue), does not answer
        silent.bind(("127.0.0.1", 0))
        silent.listen(8)
        use_daemon(monkeypatch, tmp_path, silent.getsockname()[1])
        assert await asyncio.wait_for(run_cli("state"), 5) == 1
    assert "przekroczony czas oczekiwania" in capsys.readouterr().err


@pytest.mark.usefixtures("quiet_logs")
async def test_watch_prints_stream_until_session_ends(
    private_bus: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    try:
        await wait_until(daemon.hub.active, timeout=3)
        use_daemon(monkeypatch, tmp_path, daemon.server.bound_port)
        watch = asyncio.create_task(run_cli("watch", "session"))
        await wait_until(
            lambda: any(c.topics == {"session"} for c in daemon.hub._connections), timeout=3
        )
    finally:
        await daemon.stop()
    assert await asyncio.wait_for(watch, 5) == 0
    out, err = capsys.readouterr()
    last = json.loads(out.splitlines()[-1])
    assert last["type"] == "snapshot"
    assert last["topics"]["session"]["data"]["state"] == "logging_out"
    assert set(last["topics"]) == {"session"}
    assert err == "# rozłączono, kod 4001\n"


def test_auth_google_calls_login(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_auth_google(account: str, ctx: CommandContext) -> int:
        assert isinstance(ctx, CommandContext)
        calls.append(account)
        return 7

    monkeypatch.setattr("zerknij.modules.google.login.auth_google", fake_auth_google)
    assert main(["auth", "google", "--account", "work"]) == 7
    assert main(["auth", "google", "--account", "private"]) == 7
    assert calls == ["work", "private"]


def test_auth_group_comes_from_the_google_module(capsys: pytest.CaptureFixture[str]) -> None:
    build_parser().print_help()
    assert "logowanie do usług zewnętrznych" in capsys.readouterr().out
    without_google = [module for module in BUILTIN_MODULES if module.id != "google"]
    with pytest.raises(SystemExit):
        build_parser(modules=without_google).parse_args(["auth", "google", "--account", "work"])


def test_command_context_loads_the_config_and_wraps_its_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path))
    ctx = cli.command_context()
    with pytest.raises(ModuleConfigError, match="Brak pliku konfiguracji"):
        ctx.load_config()
    (tmp_path / "config.yaml").write_text(
        "google:\n  accounts:\n    work: {email: a@example.com}\n", encoding="utf-8"
    )
    google = ctx.load_config().section(GOOGLE_SECTION)
    assert google is not None and google.accounts["work"].email == "a@example.com"
    (tmp_path / "config.yaml").write_text("nieznany: 1\n", encoding="utf-8")
    with pytest.raises(ModuleConfigError, match="nieznany: nieznany klucz"):
        ctx.load_config()


@pytest.mark.parametrize(
    "argv",
    [
        ["auth", "google", "--account", "other"],
        ["auth", "google"],
        ["auth"],
        ["auth", "microsoft", "--account", "work"],
    ],
)
def test_auth_google_argument_errors(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        build_parser().parse_args(argv)
    assert excinfo.value.code == 2


def use_claude_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    """Daemon config in `tmp_path`; `CLAUDE_CONFIG_DIR` is already set by conftest.py's guard."""
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    settings, script = paths.claude_settings_file(), paths.claude_hook_script()
    assert settings == tmp_path / "claude" / "settings.json"
    assert script == tmp_path / "config" / "claude-hook.sh"
    return settings, script


def test_claude_hooks_install_and_uninstall(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings, script = use_claude_dirs(monkeypatch, tmp_path)
    assert main(["claude-hooks", "install"]) == 0
    out, err = capsys.readouterr()
    assert settings.is_file()
    assert script.is_file()
    assert "Dodano hooki Zerknij w " in out
    assert ", ".join(HOOK_EVENTS) in out
    assert f"Skrypt hooka: {script}" in out
    assert "/hooks" in out
    assert "hook zacznie działać po pierwszym `zerknij run`" in err
    assert f"http://127.0.0.1:8765{HOOK_PATH}" in script.read_text(encoding="utf-8")
    assert shlex.quote(str(tmp_path / "config" / "api_token")) in script.read_text(encoding="utf-8")

    (tmp_path / "config" / "api_token").write_text(TOKEN + "\n", encoding="ascii")
    assert main(["claude-hooks", "install"]) == 0
    out, err = capsys.readouterr()
    assert f"Hooki Zerknij już zainstalowane w {settings}" in out
    assert err == ""

    assert main(["claude-hooks", "uninstall"]) == 0
    out, err = capsys.readouterr()
    assert f"Usunięto wpisy hooków Zerknij z {settings}: {len(HOOK_EVENTS)}" in out
    assert f"Kopia poprzedniej wersji: {settings}.bak-" in out
    assert json.loads(settings.read_text(encoding="utf-8")) == {}

    assert main(["claude-hooks", "uninstall"]) == 0
    assert f"Brak hooków Zerknij w {settings}" in capsys.readouterr().out


def test_claude_hooks_use_configured_api_address(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, script = use_claude_dirs(monkeypatch, tmp_path)
    (tmp_path / "config").mkdir(mode=0o700)
    (tmp_path / "config" / "config.yaml").write_text(
        "api:\n  listen: 0.0.0.0:9123\n  allow_lan: true\n", encoding="utf-8"
    )
    assert main(["claude-hooks", "install"]) == 0
    assert f"http://127.0.0.1:9123{HOOK_PATH}" in script.read_text(encoding="utf-8")


def test_claude_hooks_with_unreadable_config_use_the_default_api_address(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, script = use_claude_dirs(monkeypatch, tmp_path)
    (tmp_path / "config").mkdir(mode=0o700)
    (tmp_path / "config" / "config.yaml").write_text("api: [zepsute\n", encoding="utf-8")
    assert main(["claude-hooks", "install"]) == 0
    assert f"http://127.0.0.1:8765{HOOK_PATH}" in script.read_text(encoding="utf-8")


TRUST_LINES = (
    "Zaufaj hookom w Codex: uruchom codex, wpisz /hooks i zaakceptuj hooki Zerknij.\n"
    "Do tego czasu Codex je pomija, a zerknij doctor pokazuje ✘ przy „codex: zaufanie hooków”.\n"
)


def test_codex_hooks_install_and_uninstall(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    hooks_file = tmp_path / "codex" / "hooks.json"  # `CODEX_HOME` from conftest.py
    script = tmp_path / "config" / "codex-hook.sh"
    events = ", ".join(CODEX_HOOK_EVENTS)
    assert main(["codex-hooks", "install"]) == 0
    out, err = capsys.readouterr()
    assert out == (
        f"Dodano hooki Zerknij w {hooks_file}: {events}\n"
        f"Skrypt hooka: {script} (zapisany)\n" + TRUST_LINES
    )
    assert err == (
        f"Uwaga: brak {tmp_path / 'config' / 'api_token'};"
        " hook zacznie działać po pierwszym `zerknij run`\n"
    )
    assert f"http://127.0.0.1:8765{CODEX_HOOK_PATH}" in script.read_text(encoding="utf-8")

    (tmp_path / "config" / "api_token").write_text(TOKEN + "\n", encoding="ascii")
    assert main(["codex-hooks", "install"]) == 0
    out, err = capsys.readouterr()
    assert out == (
        f"Hooki Zerknij już zainstalowane w {hooks_file}\nSkrypt hooka: {script}\n" + TRUST_LINES
    )
    assert err == ""

    assert main(["codex-hooks", "uninstall"]) == 0
    out, err = capsys.readouterr()
    (backup,) = hooks_file.parent.glob("hooks.json.bak-*")
    assert out == (
        f"Usunięto wpisy hooków Zerknij z {hooks_file}: {len(CODEX_HOOK_EVENTS)}\n"
        f"Kopia poprzedniej wersji: {backup}\n"
        f"Usunięto skrypt {script}\n"
    )
    assert json.loads(hooks_file.read_text(encoding="utf-8")) == {}
    assert not script.exists()

    assert main(["codex-hooks", "uninstall"]) == 0
    assert capsys.readouterr().out == f"Brak hooków Zerknij w {hooks_file}\n"


def test_codex_hooks_install_into_a_user_file_shows_the_backup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    hooks_file = tmp_path / "codex" / "hooks.json"
    hooks_file.parent.mkdir()
    hooks_file.write_text('{"hooks": {}}\n', encoding="utf-8")
    assert main(["codex-hooks", "install"]) == 0
    (backup,) = hooks_file.parent.glob("hooks.json.bak-*")
    assert f"\nKopia poprzedniej wersji: {backup}\n" in capsys.readouterr().out


def test_codex_hooks_follow_the_configured_codex_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir(mode=0o700)
    (tmp_path / "config" / "config.yaml").write_text(
        f"version: 2\ncodex:\n  codex_home: {tmp_path / 'moj-codex'}\n", encoding="utf-8"
    )
    assert main(["codex-hooks", "install"]) == 0
    assert (tmp_path / "moj-codex" / "hooks.json").is_file()
    assert not (tmp_path / "codex").exists()


def test_codex_hooks_with_a_bad_hooks_file_exit_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    hooks_file = tmp_path / "codex" / "hooks.json"
    hooks_file.parent.mkdir()
    hooks_file.write_text('{"hooks": ', encoding="utf-8")
    for operation in ("install", "uninstall"):
        assert main(["codex-hooks", operation]) == 1
        out, err = capsys.readouterr()
        assert out == ""
        assert err == f"{hooks_file}: niepoprawny JSON (linia 1, kolumna 11); plik bez zmian\n"
    assert hooks_file.read_text(encoding="utf-8") == '{"hooks": '
    assert not (tmp_path / "config" / "codex-hook.sh").exists()


def test_codex_hooks_help_comes_with_the_module_commands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    build_parser().print_help()
    out = capsys.readouterr().out
    assert "dodaj lub usuń hooki Codex" in out
    assert out.index("codex-hooks") > out.index("claude-hooks")


def test_command_context_reads_the_client_url_on_demand(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    ctx = cli.command_context()
    assert ctx.client_url() == "http://127.0.0.1:8765"
    (tmp_path / "config").mkdir(mode=0o700)
    (tmp_path / "config" / "config.yaml").write_text(
        "api:\n  listen: '[::1]:9124'\n", encoding="utf-8"
    )
    assert ctx.client_url() == "http://[::1]:9124"


def test_claude_hooks_help_comes_with_the_module_commands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    build_parser().print_help()
    out = capsys.readouterr().out
    assert "dodaj lub usuń hooki Claude Code (§7.12)" in out
    assert out.index("claude-hooks") > out.index("install-service")


def test_claude_hooks_with_bad_settings_exit_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings, script = use_claude_dirs(monkeypatch, tmp_path)
    settings.parent.mkdir()
    settings.write_text('{"env": {"K": "ZNACZNIK"}, "hooks": ', encoding="utf-8")
    for operation in ("install", "uninstall"):
        assert main(["claude-hooks", operation]) == 1
        out, err = capsys.readouterr()
        assert out == ""
        assert err == f"{settings}: niepoprawny JSON (linia 1, kolumna 37); plik bez zmian\n"
    assert settings.read_text(encoding="utf-8") == '{"env": {"K": "ZNACZNIK"}, "hooks": '
    assert not script.exists()


# --- ui (display, task 6) ----


def ui_setup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, with_index: bool = True
) -> list[list[str]]:
    """Config with `ui.dir`, a 0600 token and a fake `LinuxLauncher.launch`; returns the saved argv."""
    use_daemon(monkeypatch, tmp_path, 8765)
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    if with_index:
        (web_dir / "index.html").write_text("<p>ekran</p>", encoding="utf-8")
    config_file = tmp_path / "config" / "config.yaml"
    config_file.write_text(
        f"api:\n  listen: 127.0.0.1:8765\nui:\n  dir: {web_dir}\n", encoding="utf-8"
    )
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    calls: list[list[str]] = []

    async def fake_launch(self: LinuxLauncher, argv: Sequence[str], **kwargs: object) -> None:
        calls.append(list(argv))

    monkeypatch.setattr(LinuxLauncher, "launch", fake_launch)
    return calls


def test_parser_knows_ui_command() -> None:
    assert build_parser().parse_args(["ui"]).command == "ui"
    with pytest.raises(SystemExit) as excinfo:
        build_parser().parse_args(["ui", "--help"])
    assert excinfo.value.code == 0


def test_ui_opens_chrome_window_and_keeps_token_out_of_argv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = ui_setup(monkeypatch, tmp_path)
    assert main(["ui"]) == 0
    assert capsys.readouterr().out.strip() == "Otwieram ekran w Chrome"
    start = tmp_path / "state" / UI_START_FILE
    assert calls == [["google-chrome", f"--app=file://{start}", "--window-size=800,480"]]
    assert TOKEN not in " ".join(calls[0])
    assert f"/ui/?token={TOKEN}" in start.read_text(encoding="utf-8")


def test_ui_without_index_exits_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = ui_setup(monkeypatch, tmp_path, with_index=False)
    assert main(["ui"]) == 1
    assert MISSING_UI_MESSAGE in capsys.readouterr().err
    assert calls == []


def test_ui_reports_launch_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ui_setup(monkeypatch, tmp_path)

    async def failing(self: LinuxLauncher, argv: Sequence[str], **kwargs: object) -> None:
        raise LaunchError("Program google-chrome zakończył się kodem 1 zaraz po uruchomieniu")

    monkeypatch.setattr(LinuxLauncher, "launch", failing)
    assert main(["ui"]) == 1
    assert "google-chrome zakończył się kodem 1" in capsys.readouterr().err


def test_ui_without_app_launcher_exits_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = ui_setup(monkeypatch, tmp_path)
    monkeypatch.setattr("zerknij.platform.current_platform", fake_platform)
    assert main(["ui"]) == 1
    assert capsys.readouterr().err == "Brak AppLauncher na tej platformie\n"
    assert calls == []
    assert not (tmp_path / "state" / UI_START_FILE).exists()


def test_install_service_without_service_installer_exits_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "config" / "deskstation").mkdir(parents=True)
    monkeypatch.setattr("zerknij.platform.current_platform", fake_platform)
    assert main(["install-service"]) == 1
    assert capsys.readouterr().err == "Brak ServiceInstaller na tej platformie\n"
    assert (tmp_path / "config" / "deskstation").is_dir()


def test_ui_without_token_file_exits_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = ui_setup(monkeypatch, tmp_path)
    (tmp_path / "config" / "api_token").unlink()
    assert main(["ui"]) == 1
    assert "daemon" in capsys.readouterr().err
    assert calls == []


def test_ui_with_broken_config_exits_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = ui_setup(monkeypatch, tmp_path)
    (tmp_path / "config" / "config.yaml").write_text("ui: {dir: x, zly: 1}\n", encoding="utf-8")
    assert main(["ui"]) == 1
    assert "błędy konfiguracji" in capsys.readouterr().err
    assert calls == []


def test_install_service_retires_old_unit_and_migrates_before_installing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from zerknij import service_unit

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    executable = tmp_path / "venv" / "bin" / "zerknij"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(service_unit, "daemon_executable", lambda: executable)
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    old_unit = tmp_path / "config" / "systemd" / "user" / "deskstation.service"
    old_unit.parent.mkdir(parents=True)
    old_unit.write_text("[Unit]\n", encoding="utf-8")
    (tmp_path / "config" / "deskstation").mkdir()

    assert cli.main(["install-service"]) == 0

    assert calls[0] == ["systemctl", "--user", "disable", "--now", "deskstation.service"]
    assert ["systemctl", "--user", "enable", "zerknij.service"] in calls
    assert not old_unit.exists()
    assert (tmp_path / "config" / "zerknij").is_dir()
    assert (tmp_path / "config" / "systemd" / "user" / "zerknij.service").exists()
    unit = tmp_path / "config" / "systemd" / "user" / "zerknij.service"
    assert capsys.readouterr().out == f"Zainstalowano {unit} i uruchomiono zerknij.service\n"


def test_install_service_without_executable_exits_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from zerknij import service_unit

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    executable = tmp_path / "venv" / "bin" / "zerknij"
    monkeypatch.setattr(service_unit, "daemon_executable", lambda: executable)

    assert main(["install-service"]) == 1

    captured = capsys.readouterr()
    assert captured.err == f"Brak {executable}; uruchom najpierw `uv sync` w katalogu projektu\n"
    assert captured.out == ""
    assert not (tmp_path / "config" / "systemd" / "user" / "zerknij.service").exists()


def _failing_load_config(monkeypatch: pytest.MonkeyPatch, seen: list[bool]) -> None:
    from zerknij.config import ConfigError

    def load(path: Path) -> Any:
        seen.append((Path(path).parent).is_dir())
        raise ConfigError("stop")

    monkeypatch.setattr(cli, "load_config", load)


def test_run_migrates_old_dirs_before_loading_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "config" / "deskstation").mkdir(parents=True)
    seen: list[bool] = []
    _failing_load_config(monkeypatch, seen)

    assert main(["run"]) == 2

    assert seen == [True]
    assert (tmp_path / "config" / "zerknij").is_dir()
    assert not (tmp_path / "config" / "deskstation").exists()


def test_run_skips_migration_while_old_unit_exists(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "config" / "deskstation").mkdir(parents=True)
    old_unit = tmp_path / "config" / "systemd" / "user" / "deskstation.service"
    old_unit.parent.mkdir(parents=True)
    old_unit.write_text("[Unit]\n", encoding="utf-8")
    _failing_load_config(monkeypatch, [])

    assert main(["run"]) == 2

    assert (tmp_path / "config" / "deskstation").is_dir()
    assert not (tmp_path / "config" / "zerknij").exists()
    assert (
        f"Znaleziono {old_unit}: przejście ze starej nazwy przez `zerknij install-service`"
        in capsys.readouterr().err
    )


@pytest.mark.parametrize("failure", ["returncode", "oserror"])
def test_install_service_stops_when_old_unit_cannot_be_retired(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if failure == "oserror":
            raise FileNotFoundError(2, "No such file or directory")
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(subprocess, "run", run)
    old_unit = tmp_path / "config" / "systemd" / "user" / "deskstation.service"
    old_unit.parent.mkdir(parents=True)
    old_unit.write_text("[Unit]\n", encoding="utf-8")
    (tmp_path / "config" / "deskstation").mkdir()

    assert main(["install-service"]) == 1

    assert old_unit.exists()
    assert (tmp_path / "config" / "deskstation").is_dir()
    assert not (tmp_path / "config" / "zerknij").exists()
    assert not (tmp_path / "config" / "systemd" / "user" / "zerknij.service").exists()
    assert "deskstation.service" in capsys.readouterr().err


V1_CONFIG = "api:\n  listen: 127.0.0.1:8765\nweather:\n  latitude: 52.2\n  longitude: 21.0\n"


def _v1_config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str = V1_CONFIG) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text(text, encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    return config_dir / "config.yaml"


def test_run_migrates_config_file_before_the_daemon_starts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _v1_config_dir(monkeypatch, tmp_path)
    seen: list[str] = []

    async def fake_run_daemon(*args: object, **kwargs: object) -> None:
        seen.append(config.read_text(encoding="utf-8"))

    monkeypatch.setattr("zerknij.app.run_daemon", fake_run_daemon)
    monkeypatch.setattr("zerknij.cli.configure_logging", lambda level, *, log_file=None: None)
    monkeypatch.setattr("zerknij.cli.masker", SecretMasker())

    assert main(["run"]) == 0

    assert len(seen) == 1 and seen[0].startswith("version: 2\n")
    backup = config.with_name("config.yaml.bak-v1")
    assert backup.read_text(encoding="utf-8") == V1_CONFIG
    assert (
        f"Konfiguracja przepisana do wersji 2: {config} (kopia: {backup}; "
        "komentarze zostały tylko w kopii)" in capsys.readouterr().err
    )


def test_run_stops_with_2_when_file_migration_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import os

    config = _v1_config_dir(monkeypatch, tmp_path)
    started: list[bool] = []

    async def fake_run_daemon(*args: object, **kwargs: object) -> None:
        started.append(True)

    def failing_replace(src: object, dst: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("zerknij.app.run_daemon", fake_run_daemon)
    monkeypatch.setattr(os, "replace", failing_replace)

    assert main(["run"]) == 2

    assert started == []
    assert config.read_text(encoding="utf-8") == V1_CONFIG
    assert "No space left on device" in capsys.readouterr().err


def test_doctor_migrates_files_and_prints_the_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from zerknij import doctor

    config = _v1_config_dir(monkeypatch, tmp_path)
    seen: list[str] = []

    async def no_checks(**_: object) -> list[Check]:
        seen.append(config.read_text(encoding="utf-8"))
        return []

    monkeypatch.setattr(doctor, "run_checks", no_checks)
    monkeypatch.setattr(cli, "configure_logging", lambda level, *, log_file=None: None)

    assert main(["doctor"]) == 0

    assert len(seen) == 1 and seen[0].startswith("version: 2\n")
    assert "Konfiguracja przepisana do wersji 2" in capsys.readouterr().err


def test_doctor_reports_failed_migration_and_still_checks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from zerknij import doctor

    text = V1_CONFIG + "unknown_key: 1\n"
    config = _v1_config_dir(monkeypatch, tmp_path, text)
    ran: list[bool] = []

    async def no_checks(**_: object) -> list[Check]:
        ran.append(True)
        return []

    monkeypatch.setattr(doctor, "run_checks", no_checks)
    monkeypatch.setattr(cli, "configure_logging", lambda level, *, log_file=None: None)

    assert main(["doctor"]) == 0

    assert ran == [True]
    assert config.read_text(encoding="utf-8") == text
    assert "unknown_key: nieznany klucz" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("text", "mode"),
    [
        ("version: 2\napi: {}\n", 0),  # unreadable
        ("version: 2\napi: [unclosed\n", 0o600),  # not YAML
        ("api: [unclosed\n", 0o600),  # no version, not YAML
    ],
)
def test_run_reports_unloadable_config_as_load_config_does(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    text: str,
    mode: int,
) -> None:
    from zerknij.config import ConfigError, load_config

    config = _v1_config_dir(monkeypatch, tmp_path, text)
    config.chmod(mode)
    with pytest.raises(ConfigError) as info:
        load_config(config)

    assert main(["run"]) == 2

    assert capsys.readouterr().err == f"{info.value}\n"
    assert sorted(p.name for p in config.parent.iterdir()) == ["config.yaml"]
