"""`zerknij …` commands (spec §4.4)."""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp

from zerknij import claude_hooks, paths
from zerknij.api.auth import TokenFileError, ensure_api_token, read_api_token
from zerknij.api.schema import schema_json
from zerknij.config import ApiConfig, ConfigError, load_config
from zerknij.config_migration import migrate_files
from zerknij.core.modules import CommandContext, Module, ModuleConfigError, SectionReader
from zerknij.logging_setup import configure_logging, masker
from zerknij.modules import BUILTIN_MODULES
from zerknij.secrets import SecretsError, load_secrets

# `state` reads from the daemon's memory; a longer wait means the daemon hangs. `action` keeps
# aiohttp's default 5 min, because an action may run up to its limit in the registry.
STATE_TIMEOUT_S = 10.0
HTTP_UNAUTHORIZED = 401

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
    sub.add_parser("install-service", help="zainstaluj i uruchom unit systemd --user")
    sub.add_parser("ui", help="otwórz ekran (klient display) w oknie Chrome 800x480")
    hooks = sub.add_parser("claude-hooks", help="dodaj lub usuń hooki Claude Code (§7.12)")
    hooks.add_argument("operation", choices=["install", "uninstall"])
    add_module_commands(sub, {}, modules)
    return parser


def _group(sub: _Subparsers, groups: dict[str, _Subparsers], name: str) -> _Subparsers:
    """The subcommands of group `name`, created on first use; `ValueError` when it cannot be."""
    if name not in groups:
        if name not in _GROUP_HELP or name in sub.choices:
            raise ValueError(f"{name!r} is not a command group")
        group = sub.add_parser(name, help=_GROUP_HELP[name])
        groups[name] = group.add_subparsers(dest="provider", required=True)
    return groups[name]


def add_module_commands(
    sub: _Subparsers, groups: dict[str, _Subparsers], modules: Sequence[Module[Any, Any]]
) -> None:
    """Module commands at the top level or under their `parent` group; a clash is `ValueError`."""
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


def command_context() -> CommandContext:
    """What a module command gets: the config loaded on demand (v1 migrated in memory only)."""
    return CommandContext(load_config=_load_config_for_command)


def _run() -> int:
    from zerknij.app import ModuleStartupError, StartupError, run_daemon
    from zerknij.platform import current_platform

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
        print(exc, file=sys.stderr)
        return 2
    configure_logging(config.logging.level)
    masker.add(token, *secrets.mask_values())
    try:
        asyncio.run(run_daemon(config, token=token, secrets=secrets, db_path=paths.state_db_file()))
    except ModuleStartupError as exc:
        print(exc, file=sys.stderr)
        return 2  # a configuration problem, as for ConfigError
    except StartupError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def _ui() -> int:
    from zerknij.platform import Capability, current_platform
    from zerknij.platform.launcher import LaunchError
    from zerknij.ui_launch import UiLaunchError, open_ui

    launcher = current_platform().launcher
    if launcher is None:
        print(f"Brak {Capability.AppLauncher} na tej platformie", file=sys.stderr)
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


def _install_service() -> int:
    """Rename migration first (old unit, then directories and hooks), then the new service."""
    from zerknij import service_unit
    from zerknij.platform import Capability, current_platform
    from zerknij.platform.service import ServiceError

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
    try:
        report = service.install(service_unit.daemon_executable())
    except ServiceError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    for line in report:
        print(line)
    return 0


def _client_api() -> ApiConfig:
    try:
        return load_config(paths.config_file()).api
    except ConfigError:
        return ApiConfig()


def _migrate_legacy() -> None:
    """Installation from before the rename (issue #3): directories, then the Claude Code hooks."""
    from zerknij import legacy

    report = legacy.migrate_dirs()
    report += legacy.migrate_hooks(
        lambda: f"{_client_api().client_url}{claude_hooks.HOOK_URL_PATH}", now=datetime.now()
    )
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


RELOAD_NOTE = "Działające sesje Claude Code wczytają zmianę same (`/hooks` pokazuje wpisy)."


def _claude_hooks(operation: str) -> int:
    settings = paths.claude_settings_file()
    # Absolute paths, because Claude Code runs the hook in the session directory.
    script = paths.claude_hook_script().absolute()
    token_file = paths.api_token_file().absolute()
    try:
        if operation == "install":
            url = f"{_client_api().client_url}{claude_hooks.HOOK_URL_PATH}"
            installed = claude_hooks.install(
                settings, script, token_file=token_file, url=url, now=datetime.now()
            )
            _report_install(installed, settings, script, token_file)
        else:
            _report_uninstall(
                claude_hooks.uninstall(settings, script, now=datetime.now()), settings
            )
    except claude_hooks.HooksError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def _report_install(
    result: claude_hooks.InstallResult, settings: Path, script: Path, token_file: Path
) -> None:
    if result.added_events:
        print(f"Dodano hooki Zerknij w {settings}: {', '.join(result.added_events)}")
    else:
        print(f"Hooki Zerknij już zainstalowane w {settings}")
    if result.backup is not None:
        print(f"Kopia poprzedniej wersji: {result.backup}")
    print(f"Skrypt hooka: {script}" + (" (zapisany)" if result.script_changed else ""))
    if not token_file.exists():
        print(
            f"Uwaga: brak {token_file}; hook zacznie działać po pierwszym `zerknij run`",
            file=sys.stderr,
        )
    if result.settings_changed:
        print(RELOAD_NOTE)


def _report_uninstall(result: claude_hooks.UninstallResult, settings: Path) -> None:
    if not result.removed:
        print(f"Brak hooków Zerknij w {settings}")
        return
    print(f"Usunięto wpisy hooków Zerknij z {settings}: {result.removed}")
    if result.backup is not None:
        print(f"Kopia poprzedniej wersji: {result.backup}")
    print(RELOAD_NOTE)


def _rejected(status: int) -> str:
    if status == HTTP_UNAUTHORIZED:
        return f"Daemon odrzucił token z {paths.api_token_file()} (HTTP 401)"
    return f"Daemon odrzucił żądanie: HTTP {status}"


def main(
    argv: list[str] | None = None, *, modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES
) -> int:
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
    if args.command == "ui":
        return _ui()
    if args.command == "claude-hooks":
        return _claude_hooks(args.operation)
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
