"""`zerknij …` commands (spec §4.4)."""

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp
import structlog

from zerknij import paths, quit_marker
from zerknij.api.auth import TokenFileError, ensure_api_token, read_api_token
from zerknij.api.schema import schema_json
from zerknij.config import ApiConfig, ConfigError, load_config
from zerknij.config_migration import migrate_files
from zerknij.core.modules import CommandContext, Module, ModuleConfigError, SectionReader
from zerknij.logging_setup import configure_logging, masker
from zerknij.modules import BUILTIN_MODULES
from zerknij.paths import BundleError
from zerknij.platform import login as platform_login
from zerknij.platform.service import ServiceError, ServiceInstaller
from zerknij.secrets import SecretsError, load_secrets

# `state` reads from the daemon's memory; a longer wait means the daemon hangs. `action` keeps
# aiohttp's default 5 min, because an action may run up to its limit in the registry.
STATE_TIMEOUT_S = 10.0
HTTP_UNAUTHORIZED = 401
HTTP_CONFLICT = 409

type _Subparsers = argparse._SubParsersAction[argparse.ArgumentParser]

# Command groups a module command may name as its `parent`, with their help.
_GROUP_HELP = {"auth": "logowanie do usług zewnętrznych"}


def build_parser(
    modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES,
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zerknij", description="Zerknij daemon")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="uruchom daemona na pierwszym planie")
    watch = sub.add_parser("watch", help="podgląd strumienia WS na żywo")
    watch.add_argument("topics", nargs="*", help="zawęż do tematów")
    state = sub.add_parser("state", help="jednorazowy zrzut stanu")
    state.add_argument("topic", nargs="?")
    action = sub.add_parser("action", help="wywołaj akcję")
    action.add_argument("name")
    action.add_argument("params", nargs="?", default="{}", help="parametry jako JSON")
    sub.add_parser("schema", help="wypisz JSON Schema protokołu")
    doctor = sub.add_parser("doctor", help="sprawdź konfigurację i integracje")
    doctor.add_argument(
        "--discover-repos",
        action="store_true",
        help=(
            "wypisz repo Bitbucketa z moim review w 30 dniach, których nie ma"
            " w atlassian.bitbucket.repos"
        ),
    )
    sub.add_parser("install-service", help="zainstaluj i uruchom usługę daemona")
    bundle_install = sub.add_parser(
        "bundle-install", help="przygotuj instalację z instalatora (config, autostart)"
    )
    bundle_install.add_argument(
        "--report", type=Path, help="zapisz tu komunikat błędu (dla instalatora)"
    )
    sub.add_parser("service-stop", help="zatrzymaj daemona uruchomionego przez usługę")
    sub.add_parser("bundle-uninstall", help="usuń autostart i hooki przed odinstalowaniem")
    sub.add_parser("ui", help="otwórz ekran (klient display) w oknie Chrome 800x480")
    sub.add_parser("settings", help="otwórz panel ustawień w przeglądarce")
    add_module_commands(sub, modules)
    return parser


def _group(sub: _Subparsers, groups: dict[str, _Subparsers], name: str) -> _Subparsers:
    """The subcommands of group `name`, created on first use; `ValueError` when it cannot be."""
    if name not in groups:
        if name not in _GROUP_HELP or name in sub.choices:
            raise ValueError(f"{name!r} is not a command group")
        group = sub.add_parser(name, help=_GROUP_HELP[name])
        groups[name] = group.add_subparsers(dest="provider", required=True)
    return groups[name]


def add_module_commands(sub: _Subparsers, modules: Sequence[Module[Any, Any]]) -> None:
    """Module commands at the top level or under their `parent` group; a clash is `ValueError`."""
    groups: dict[str, _Subparsers] = {}
    for module in modules:
        for command in module.commands:
            try:
                target = sub if command.parent is None else _group(sub, groups, command.parent)
            except ValueError as exc:
                raise ValueError(f"module {module.id!r}: command {command.name!r}: {exc}") from exc
            if command.name in target.choices:
                raise ValueError(
                    f"module {module.id!r}: command {command.name!r} is already defined"
                )
            sub_parser = target.add_parser(command.name, help=command.help)
            command.configure(sub_parser)
            sub_parser.set_defaults(module_command=command.run)


def _load_config_for_command() -> SectionReader:
    try:
        return load_config(paths.config_file())
    except ConfigError as exc:
        raise ModuleConfigError(str(exc)) from exc


def _client_url() -> str:
    return _client_api().client_url


def command_context() -> CommandContext:
    """What a module command gets: the config loaded on demand (v1 migrated in memory only) and
    the daemon's address from its `api` section (the default `api` when the config is unreadable).
    """
    return CommandContext(load_config=_load_config_for_command, client_url=_client_url)


def _run(current_login: Callable[[], str | None] = platform_login.current_login) -> int:
    from zerknij.app import ModuleStartupError, StartupError, run_daemon
    from zerknij.platform import current_platform

    # Without a journal (`pythonw.exe` has no stdout) logging goes to the file before anything
    # else runs, startup errors included.
    log_file = paths.log_file()
    if log_file is not None:
        configure_logging("INFO", log_file=log_file)
    try:
        paths.bundle()  # a broken installation stops the start before any state is touched
    except BundleError as exc:
        return _startup_failed(exc, 2, log_file)
    if _quit_until_next_login(paths.state_dir(), current_login):
        return 0
    service = current_platform().service
    if service is not None and service.legacy_installed():
        # An old daemon may still be running on the old directories: we do not touch them from under
        # it.
        print(
            f"Znaleziono {service.legacy_location()}: przejście ze starej nazwy przez"
            " `zerknij install-service`",
            file=sys.stderr,
        )
    else:
        _migrate_legacy()
    try:
        _migrate_files()
        config = load_config(paths.config_file())
        secrets = load_secrets(paths.secrets_file(), config)
        token = ensure_api_token(paths.api_token_file())
    except (ConfigError, SecretsError, TokenFileError) as exc:
        return _startup_failed(exc, 2, log_file)
    if log_file is None:
        configure_logging(config.logging.level)
    else:
        configure_logging(config.logging.level, log_file=log_file)
    masker.add(token, *secrets.mask_values())
    try:
        restart = asyncio.run(
            run_daemon(
                config,
                token=token,
                secrets=secrets,
                db_path=paths.state_db_file(),
                state_dir=paths.state_dir(),
            )
        )
    except ModuleStartupError as exc:
        return _startup_failed(exc, 2, log_file)  # a configuration problem, as for ConfigError
    except StartupError as exc:
        return _startup_failed(exc, 1, log_file)
    if restart:
        # A panel save outside the service: the same command again, with the files as saved.
        from zerknij.platform import processes

        processes.reexec()
    return 0


def _quit_until_next_login(state_dir: Path, current_login: Callable[[], str | None]) -> bool:
    """Whether a quit marker ("Zakończ" in the tray) names this login, so `run` exits at once.

    The login is asked for only when the marker names one. Any other marker (another login, an
    unknown login, malformed, unreadable) is removed and the start goes on, also when removing it
    fails.
    """
    if not quit_marker.exists(state_dir):
        return False
    log = structlog.get_logger("zerknij.cli")
    marker = quit_marker.read(state_dir)
    if marker is not None:
        login = current_login()
        if login is not None and marker == login:
            log.info("quit_marker_skip")
            return True
    try:
        quit_marker.remove(state_dir)
    except OSError as exc:
        log.warning("quit_marker_remove_failed", error=type(exc).__name__)
    else:
        log.info("quit_marker_removed")
    return False


async def _start_after_quit(service: ServiceInstaller | None) -> str | None:
    """`ui` and `settings` after "Zakończ" in the tray (a quit marker): removes the marker,
    starts the service (when the platform has one) and waits for the API.

    The error message when the daemon is not up after that; `None` when it is, and right away
    without a marker.
    """
    from zerknij import bundle_commands

    if not quit_marker.exists(paths.state_dir()):
        return None
    failure = bundle_commands.remove_quit_marker()
    if failure is not None:
        return failure
    if service is not None:
        try:
            for line in service.start():
                print(line)
        except ServiceError as exc:
            return exc.message
    up = await bundle_commands.wait_api_up(
        _client_url(), paths.api_token_file(), bundle_commands.UP_TIMEOUT_S
    )
    return None if up else bundle_commands.up_timeout_message()


def _startup_failed(exc: Exception, code: int, log_file: Path | None) -> int:
    """Reports a startup error on stderr and, when logging goes to a file, in the log too."""
    print(exc, file=sys.stderr)
    if log_file is not None:
        structlog.get_logger("zerknij.cli").error("startup_failed", error=str(exc))
    return code


def _ui() -> int:
    from zerknij.platform import Capability, current_platform
    from zerknij.platform.launcher import LaunchError
    from zerknij.ui_launch import UiLaunchError, open_ui

    platform = current_platform()
    launcher = platform.launcher
    if launcher is None:
        print(f"Brak {Capability.AppLauncher} na tej platformie", file=sys.stderr)
        return 1
    failure = asyncio.run(_start_after_quit(platform.service))
    if failure is not None:
        print(failure, file=sys.stderr)
        return 1
    try:
        config = load_config(paths.config_file())
        token = read_api_token(paths.api_token_file())
        asyncio.run(open_ui(config, token, launcher=launcher))
    except FileNotFoundError:
        print(f"Brak {paths.api_token_file()}; czy daemon był uruchomiony?", file=sys.stderr)
        return 1
    except (ConfigError, TokenFileError, UiLaunchError, LaunchError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print("Otwieram ekran w Chrome")
    return 0


async def _settings() -> int:
    """A login code from the daemon (API token), then the panel through a private start page."""
    from zerknij.platform import Capability, current_platform
    from zerknij.platform.launcher import LaunchError
    from zerknij.settings.access import CODE_PATH, PANEL_UNAVAILABLE_MESSAGE, panel_available
    from zerknij.ui_launch import UiLaunchError, open_settings

    platform = current_platform()
    launcher = platform.launcher
    if launcher is None:
        print(f"Brak {Capability.AppLauncher} na tej platformie", file=sys.stderr)
        return 1
    failure = await _start_after_quit(platform.service)
    if failure is not None:
        print(failure, file=sys.stderr)
        return 1
    try:
        config = load_config(paths.config_file())
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1
    if not panel_available(config.api.host):
        print(PANEL_UNAVAILABLE_MESSAGE, file=sys.stderr)
        return 1
    token = read_api_token(paths.api_token_file())
    headers = {"Authorization": f"Bearer {token}"}
    timeout = aiohttp.ClientTimeout(total=STATE_TIMEOUT_S)
    async with (
        aiohttp.ClientSession(headers=headers, timeout=timeout) as http,
        http.post(f"{config.api.client_url}{CODE_PATH}") as response,
    ):
        if response.status == HTTP_CONFLICT:
            # The running daemon listens elsewhere than the config file says now.
            print(PANEL_UNAVAILABLE_MESSAGE, file=sys.stderr)
            return 1
        response.raise_for_status()
        body = await response.json()
    code = body.get("code") if isinstance(body, dict) else None
    if not isinstance(code, str) or not code:
        print("Odpowiedź daemona nie zawiera kodu logowania", file=sys.stderr)
        return 1
    try:
        await open_settings(config, code, launcher=launcher)
    except (UiLaunchError, LaunchError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print("Otwieram panel ustawień w przeglądarce")
    return 0


def _install_service() -> int:
    """Rename migration first (old unit, then directories and hooks), then the new service."""
    from zerknij import service_unit
    from zerknij.bundle_commands import remove_quit_marker
    from zerknij.platform import Capability, current_platform

    service = current_platform().service
    if service is None:
        print(f"Brak {Capability.ServiceInstaller} na tej platformie", file=sys.stderr)
        return 1
    try:
        retired = service.retire_legacy()
    except ServiceError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    for line in retired:
        print(line, file=sys.stderr)
    _migrate_legacy()
    # A service started with the quit marker of this login would exit at once.
    failure = remove_quit_marker()
    if failure is not None:
        print(failure, file=sys.stderr)
        return 1
    try:
        report = service.install(service_unit.daemon_executable())
    except ServiceError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    for line in report:
        print(line)
    return 0


def _module_command_runner(
    modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES,
) -> Callable[[list[str]], int]:
    """Runs a module command given as `argv` (`["claude-hooks", "uninstall"]`) through the parser
    like `main` does, so that core code needs no module internals."""
    parser = build_parser(modules)

    def run(argv: list[str]) -> int:
        args = parser.parse_args(argv)
        command = getattr(args, "module_command", None)
        if command is None:
            raise ValueError(f"not a module command: {argv[0]}")
        result: int = command(args, command_context())
        return result

    return run


def _bundle_command(report: Path | None = None) -> paths.Bundle | None:
    """The installed bundle; `None` (with the reason on stderr and in `report`) in a checkout or
    when it is broken."""
    from zerknij.bundle_commands import BUNDLE_ONLY_MESSAGE, report_failure

    try:
        bundle = paths.bundle()
    except BundleError as exc:
        report_failure(str(exc), report)
        return None
    if bundle is None:
        report_failure(BUNDLE_ONLY_MESSAGE, report)
    return bundle


def _bundle_install(report: Path | None) -> int:
    from zerknij import service_unit
    from zerknij.bundle_commands import bundle_install
    from zerknij.platform import current_platform

    bundle = _bundle_command(report)
    if bundle is None:
        return 1
    service = current_platform().service
    if service is None:
        return _missing_service(report)
    return bundle_install(
        bundle=bundle,
        service=service,
        executable=service_unit.daemon_executable(),
        report=report,
    )


def _service_stop() -> int:
    from zerknij.bundle_commands import service_stop
    from zerknij.platform import current_platform

    service = current_platform().service
    if service is None:
        return _missing_service()
    return service_stop(service=service, client_url=_client_url())


def _bundle_uninstall() -> int:
    from zerknij import service_unit
    from zerknij.bundle_commands import bundle_uninstall
    from zerknij.platform import current_platform

    if _bundle_command() is None:
        return 1
    service = current_platform().service
    if service is None:
        return _missing_service()
    return bundle_uninstall(
        service=service,
        executable=service_unit.daemon_executable(),
        client_url=_client_url(),
        run_command=_module_command_runner(),
    )


def _missing_service(report: Path | None = None) -> int:
    from zerknij.bundle_commands import report_failure
    from zerknij.platform import Capability

    return report_failure(f"Brak {Capability.ServiceInstaller} na tej platformie", report)


def _client_api() -> ApiConfig:
    try:
        return load_config(paths.config_file()).api
    except ConfigError:
        return ApiConfig()


def _migrate_legacy() -> None:
    """Installation from before the rename (issue #3): directories, then the Claude Code hooks."""
    from zerknij import legacy

    report = legacy.migrate_dirs()
    report += legacy.migrate_hooks(_client_url, now=datetime.now())
    for line in report:
        print(line, file=sys.stderr)


def _migrate_files() -> None:
    """Config and secrets files from layout v1 to v2. Error: ConfigError or SecretsError."""
    for line in migrate_files(paths.config_file(), paths.secrets_file()):
        print(line, file=sys.stderr)


async def _state(topic: str | None) -> int:
    api, token = _client_api(), read_api_token(paths.api_token_file())
    headers = {"Authorization": f"Bearer {token}"}
    timeout = aiohttp.ClientTimeout(total=STATE_TIMEOUT_S)
    async with (
        aiohttp.ClientSession(headers=headers, timeout=timeout) as http,
        http.get(f"{api.client_url}/api/v1/state") as response,
    ):
        response.raise_for_status()
        body = await response.json()
    topics = body["topics"]
    if topic is not None and topic not in topics:
        print(f"Nieznany temat {topic!r}; dostępne: {', '.join(topics)}", file=sys.stderr)
        return 1
    output = topics[topic] if topic is not None else body
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


async def _action(name: str, params_json: str) -> int:
    try:
        params = json.loads(params_json)
    except json.JSONDecodeError as exc:
        print(f"Parametry akcji nie są poprawnym JSON-em: {exc}", file=sys.stderr)
        return 1
    api, token = _client_api(), read_api_token(paths.api_token_file())
    async with (
        aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as http,
        http.post(f"{api.client_url}/api/v1/actions/{name}", json=params) as response,
    ):
        body = await response.json()
    print(json.dumps(body, indent=2, ensure_ascii=False))
    return 0 if body.get("ok") else 1


async def _watch(topics: list[str]) -> int:
    api, token = _client_api(), read_api_token(paths.api_token_file())
    async with (
        aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as http,
        http.ws_connect(f"{api.client_url}/api/v1/ws") as ws,
    ):
        if topics:
            await ws.send_json({"v": 1, "type": "subscribe", "topics": topics})
        async for message in ws:
            if message.type == aiohttp.WSMsgType.TEXT:
                print(message.data, flush=True)
        print(f"# rozłączono, kod {ws.close_code}", file=sys.stderr)
    return 0


def _rejected(status: int) -> str:
    if status == HTTP_UNAUTHORIZED:
        return f"Daemon odrzucił token z {paths.api_token_file()} (HTTP 401)"
    return f"Daemon odrzucił żądanie: HTTP {status}"


def _tolerant_output() -> None:
    """A character the output's encoding lacks is printed escaped instead of failing the command:
    Windows writes a pipe or a file in the ANSI code page (cp1250 for Polish), which has no `✔`
    or `✘`. A console takes Unicode, and `pythonw.exe` has no output (`None`)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(errors="backslashreplace")


def main(
    argv: list[str] | None = None, *, modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES
) -> int:
    _tolerant_output()
    args = build_parser(modules).parse_args(argv)
    module_command = getattr(args, "module_command", None)
    if module_command is not None:
        result: int = module_command(args, command_context())
        return result
    if args.command == "run":
        return _run()
    if args.command == "schema":
        print(schema_json(), end="")
        return 0
    if args.command == "install-service":
        return _install_service()
    if args.command == "bundle-install":
        return _bundle_install(args.report)
    if args.command == "service-stop":
        return _service_stop()
    if args.command == "bundle-uninstall":
        return _bundle_uninstall()
    if args.command == "ui":
        return _ui()
    if args.command == "doctor":
        from zerknij.doctor import print_checks, run_checks

        # Integration logs (masked) only from WARNING, so that they do not mix with the results.
        configure_logging("WARNING")
        try:
            _migrate_files()
        except (ConfigError, SecretsError) as exc:
            print(exc, file=sys.stderr)  # the config and secrets checks show it again
        return print_checks(asyncio.run(run_checks(discover_repos=args.discover_repos)))
    try:
        if args.command == "state":
            return asyncio.run(_state(args.topic))
        if args.command == "action":
            return asyncio.run(_action(args.name, args.params))
        if args.command == "settings":
            return asyncio.run(_settings())
        return asyncio.run(_watch(args.topics))
    except FileNotFoundError:
        print(f"Brak {paths.api_token_file()}; czy daemon był uruchomiony?", file=sys.stderr)
    except TokenFileError as exc:
        print(exc, file=sys.stderr)
    except json.JSONDecodeError as exc:
        print(f"Odpowiedź daemona nie jest poprawnym JSON-em: {exc}", file=sys.stderr)
    except aiohttp.ClientResponseError as exc:
        # Also 401 and a non-JSON response (ContentTypeError) and a rejected WS handshake.
        print(_rejected(exc.status), file=sys.stderr)
    except TimeoutError:
        print("Daemon nie odpowiada: przekroczony czas oczekiwania", file=sys.stderr)
    except aiohttp.ClientError as exc:
        print(f"Daemon nie odpowiada: {exc}", file=sys.stderr)
    except KeyboardInterrupt:
        return 0
    return 1
