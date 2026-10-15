"""`zerknij doctor` (spec §4.4): configuration and integration checks.

`doctor` writes nothing: not the config, token or database, nor Claude Code's `settings.json` or
hook script.
"""

import asyncio
import inspect
import os
import shutil
import stat
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import httpx

from zerknij import claude_hooks, paths
from zerknij.actions.branch import parse_bitbucket_remote, ticket_from_branch
from zerknij.api.auth import TokenFileError, read_api_token
from zerknij.config import (
    ATLASSIAN_SECTION,
    CLAUDE_SECTION,
    WEATHER_SECTION,
    ApiConfig,
    AtlassianSection,
    ClaudeConfig,
    Config,
    ConfigError,
    load_config,
)
from zerknij.core.actions import ActionRegistry
from zerknij.core.checks import Check
from zerknij.core.clock import TZ, WEEKDAYS_SHORT_PL, SystemClock
from zerknij.core.db import Database
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.git import GitError, current_branch, remote_url
from zerknij.core.http import make_http_client
from zerknij.core.loader import BuiltModule, build_modules, resolve
from zerknij.core.modules import (
    DoctorCheck,
    Module,
    ModuleConfigError,
    ModuleContext,
    ServiceKey,
)
from zerknij.core.seen import SeenStore
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.doctor_desktop import desktop_checks
from zerknij.doctor_google import google_checks
from zerknij.integrations.anthropic_usage import AnthropicUsageClient
from zerknij.integrations.bitbucket import BitbucketClient
from zerknij.integrations.ccusage import CcusageClient
from zerknij.integrations.claude_credentials import ensure_not_expired, read_credentials
from zerknij.integrations.jira import JiraClient, build_jql
from zerknij.integrations.openmeteo import OpenMeteoClient
from zerknij.logging_setup import masker
from zerknij.modules import BUILTIN_MODULES
from zerknij.platform import Capability, Platform, current_platform
from zerknij.platform.serial import SerialPorts
from zerknij.secrets import AtlassianSecrets, Secrets, SecretsError, load_secrets
from zerknij.sources.claude_usage import UsageWindow, parse_usage
from zerknij.sources.health import DisplayUsbHealth
from zerknij.sources.jira import find_unknown_statuses, format_unknown_statuses
from zerknij.sources.weather import parse_forecast
from zerknij.usblink.link import safe_firmware

# A hung daemon must not stop `doctor` from producing a result.
API_TIMEOUT_S = 5.0
DISCOVERY_NAME = "Bitbucket: repo z review (30 dni)"
# The key of a module's `optional_checks` run by `--discover-repos`.
DISCOVER_REPOS_OPTION = "discover-repos"
DISCOVERY_DAYS = 30
DISCOVERY_CONCURRENCY = 4
MISSING = "—"
HOOKS_HINT = "(zerknij claude-hooks install)"


def check_config() -> tuple[Check, Config | None]:
    path = paths.config_file()
    try:
        config = load_config(path)
    except ConfigError as exc:
        return Check("config", False, str(exc)), None
    return Check("config", True, str(path)), config


def check_token() -> tuple[Check, str | None]:
    path = paths.api_token_file()
    try:
        token = read_api_token(path)
    except FileNotFoundError:
        return Check("token API", False, f"brak {path}; powstanie przy pierwszym `run`"), None
    except TokenFileError as exc:
        return Check("token API", False, str(exc)), None
    return Check("token API", True, str(path)), token


def check_secrets(config: Config | None) -> tuple[Check, Secrets | None]:
    """`secrets.yaml` (spec §4.3): mode 0600 and the sections required by the config."""
    name = "sekrety"
    if config is None:
        return Check(name, False, "pominięto: błąd config.yaml"), None
    path = paths.secrets_file()
    try:
        secrets = load_secrets(path, config)
        mode = stat.S_IMODE(path.stat().st_mode)
    except SecretsError as exc:
        return Check(name, False, str(exc)), None
    except FileNotFoundError:
        detail = f"brak {path} (niepotrzebny: żadna sekcja config.yaml go nie wymaga)"
        return Check(name, True, detail), secrets
    except OSError as exc:
        return Check(name, False, f"{path}: nie można odczytać pliku ({exc.strerror})"), None
    sections = ", ".join(_present_secrets(secrets)) or "brak"
    return Check(name, True, f"{path} ({mode:04o}, sekcje: {sections})"), secrets


def _present_secrets(secrets: Secrets) -> list[str]:
    """`section.field` of every secret present in the file."""
    return [
        f"{section_id}.{field}"
        for section_id, model in secrets.sections.items()
        for field in type(model).model_fields
        if getattr(model, field) is not None
    ]


def _credentials(secrets: Secrets | None) -> AtlassianSecrets:
    # No secrets (or no atlassian section in them) reads as one without credentials.
    section = secrets.section(ATLASSIAN_SECTION) if secrets is not None else None
    return section or AtlassianSecrets()


def _atlassian(config: Config) -> AtlassianSection:
    # An absent section reads as one without jira, bitbucket and dev_repo.
    return config.section(ATLASSIAN_SECTION) or AtlassianSection()


def _claude(config: Config) -> ClaudeConfig:
    claude = config.section(CLAUDE_SECTION)
    assert claude is not None  # enabled by default
    return claude


async def check_weather(config: Config) -> Check:
    weather = config.section(WEATHER_SECTION)
    if weather is None:
        return Check("pogoda", True, "wyłączona (brak sekcji weather)")
    async with make_http_client() as http:
        try:
            raw = await OpenMeteoClient(http).forecast(weather.latitude, weather.longitude)
            data = parse_forecast(raw, SystemClock().now())
        except SourceFailure as exc:
            return Check("pogoda", False, exc.message)
    return Check("pogoda", True, f"{data.temp_c:.1f} °C, {data.description}")


async def check_jira(config: Config, secrets: Secrets | None) -> list[Check]:
    """Status names from `jira.statuses` and one search (spec §7.4)."""
    jira = _atlassian(config).jira
    if jira is None:
        return [Check("Jira", True, "wyłączona (brak sekcji jira)")]
    credentials = _credentials(secrets).jira
    if credentials is None:
        return [Check("Jira", False, "pominięto: brak poświadczeń z secrets.yaml")]
    async with make_http_client() as http:
        client = JiraClient(http, api_url=jira.api_url, credentials=credentials)
        try:
            unknown = find_unknown_statuses(jira.statuses, await client.status_names())
        except SourceFailure as exc:
            statuses = Check("Jira: statusy", False, exc.message)
        else:
            if unknown:
                statuses = Check("Jira: statusy", False, format_unknown_statuses(unknown))
            else:
                detail = f"{len(jira.statuses)} nazw z jira.statuses istnieje"
                statuses = Check("Jira: statusy", True, detail)
        try:
            issues = await client.search(build_jql(jira.statuses))
        except SourceFailure as exc:
            search = Check("Jira", False, exc.message)
        else:
            search = Check("Jira", True, f"{len(issues)} ticketów, API: {jira.api_url}")
    return [statuses, search]


async def check_dev_repo(config: Config) -> Check:
    """`dev_repo`: branch, ticket from the branch and origin (the `branch.*` actions and
    `"@branch"`).
    """
    name = "dev_repo"
    atlassian = _atlassian(config)
    if atlassian.dev_repo is None:
        return Check(
            name, True, 'brak dev_repo w config.yaml (akcje branch.* i "@branch" niedostępne)'
        )
    try:
        branch = await current_branch(atlassian.dev_repo)
    except GitError as exc:
        return Check(name, False, str(exc))
    ticket = ticket_from_branch(branch, atlassian.branch.pattern) if branch else None
    try:
        remote = parse_bitbucket_remote(await remote_url(atlassian.dev_repo))
    except GitError:  # no origin
        remote = None
    detail = f"{f'gałąź {branch}' if branch else 'odłączony HEAD'}, ticket {ticket or 'brak'}, "
    if remote is not None:
        return Check(name, True, f"{detail}origin: {remote.workspace}/{remote.repo}")
    detail += "origin poza Bitbucketem"
    if atlassian.bitbucket is not None:
        return Check(name, False, f"{detail}; branch.open_pr nie zadziała")
    return Check(name, True, detail)


async def check_bitbucket(config: Config, secrets: Secrets | None) -> list[Check]:
    """One query for PRs to review in every repo from `bitbucket.repos` (spec §7.5)."""
    bitbucket = _atlassian(config).bitbucket
    if bitbucket is None:
        return [Check("Bitbucket", True, "wyłączony (brak sekcji bitbucket)")]
    credentials = _credentials(secrets).bitbucket
    if credentials is None:
        return [Check("Bitbucket", False, "pominięto: brak poświadczeń z secrets.yaml")]
    async with make_http_client() as http:
        client = BitbucketClient(http, credentials=credentials)
        try:
            uuid = await client.user_uuid()
            count = 0
            for repo in bitbucket.repos:
                count += len(await client.review_prs(bitbucket.workspace, repo, uuid))
        except SourceFailure as exc:
            return [Check("Bitbucket", False, exc.message)]
    return [Check("Bitbucket", True, f"{count} PR do review w {len(bitbucket.repos)} repo")]


async def check_repo_discovery(
    config: Config, secrets: Secrets | None, *, now: datetime | None = None
) -> Check:
    """Workspace repos with my review in the last 30 days that are not in `bitbucket.repos`."""
    name = DISCOVERY_NAME
    bitbucket = _atlassian(config).bitbucket
    if bitbucket is None:
        return Check(name, False, "pominięto: brak sekcji bitbucket w config.yaml")
    credentials = _credentials(secrets).bitbucket
    if credentials is None:
        return Check(name, False, "pominięto: brak poświadczeń z secrets.yaml")
    since = (now or datetime.now(UTC)).astimezone(UTC) - timedelta(days=DISCOVERY_DAYS)
    limit = asyncio.Semaphore(DISCOVERY_CONCURRENCY)
    async with make_http_client() as http:
        client = BitbucketClient(http, credentials=credentials)

        async def reviewed(repo: str, uuid: str) -> bool:
            async with limit:
                return await client.reviewed_since(bitbucket.workspace, repo, uuid, since)

        tasks: list[asyncio.Task[bool]] = []
        try:
            uuid = await client.user_uuid()
            slugs = sorted(await client.workspace_repos(bitbucket.workspace))
            tasks = [asyncio.create_task(reviewed(slug, uuid)) for slug in slugs]
            hits = await asyncio.gather(*tasks)
        except SourceFailure as exc:
            return Check(name, False, exc.message)
        finally:
            # After the first error there is no point in running the remaining queries (the client
            # is closing).
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    found = [slug for slug, hit in zip(slugs, hits, strict=True) if hit]
    if not found:
        return Check(name, True, f"brak repo z review w {DISCOVERY_DAYS} dniach")
    detail = f"repo z review: {', '.join(found)}"
    missing = [slug for slug in found if slug not in bitbucket.repos]
    if missing:
        return Check(name, False, f"{detail}; brak w bitbucket.repos: {', '.join(missing)}")
    return Check(name, True, f"{detail}; wszystkie w bitbucket.repos")


def _percent(window: UsageWindow | None) -> str:
    if window is None or window.used_pct is None:
        return MISSING
    return f"{window.used_pct:.0f}%"


def _reset(window: UsageWindow | None, *, with_weekday: bool) -> str:
    if window is None or window.resets_at is None:
        return MISSING
    moment = window.resets_at
    clock = moment.strftime("%H:%M")
    return f"{WEEKDAYS_SHORT_PL[moment.weekday()]} {clock}" if with_weekday else clock


def _valid_until(expires_at: datetime | None) -> str:
    if expires_at is None:
        return MISSING
    return expires_at.astimezone(TZ).strftime("%Y-%m-%d %H:%M")


async def check_claude_usage(config: Config) -> Check:
    """One limits query; the detail consists of numbers and times, never of the token."""
    name = "claude: limity"
    try:
        credentials = read_credentials(_claude(config).credentials_file)
        ensure_not_expired(credentials, SystemClock().now())
        async with make_http_client() as http:
            raw = await AnthropicUsageClient(http).fetch(credentials.access_token)
        data = parse_usage(raw)
    except SourceFailure as exc:
        return Check(name, False, exc.message)
    session, weekly = data.session_5h, data.weekly
    detail = (
        f"5h: {_percent(session)} (reset {_reset(session, with_weekday=False)}), "
        f"tydzień: {_percent(weekly)} (reset {_reset(weekly, with_weekday=True)}), "
        f"token ważny do {_valid_until(credentials.expires_at)}"
    )
    return Check(name, True, detail)


async def check_ccusage(config: Config) -> Check:
    name = "claude: ccusage"
    try:
        stats = await CcusageClient(_claude(config).ccusage_command).stats(
            SystemClock().now().date()
        )
    except SourceFailure as exc:
        return Check(name, False, exc.message)
    tokens = f"{stats.today.tokens:,}".replace(",", " ")
    detail = (
        f"dziś: {tokens} tokenów, ${stats.today.cost_usd:.2f}; "
        f"miesiąc: ${stats.month.cost_usd:.2f} (szacunek po cenach API)"
    )
    return Check(name, True, detail)


def _script_is_current(script: Path, expected: str) -> bool:
    try:
        with script.open("rb") as handle:
            mode = stat.S_IMODE(os.fstat(handle.fileno()).st_mode)
            return mode == claude_hooks.SCRIPT_MODE and handle.read() == expected.encode("utf-8")
    except OSError:
        return False


def check_claude_hooks(api: ApiConfig) -> Check:
    """Entries in `settings.json` and the script as `claude-hooks install` would leave them now."""
    name = "claude: hooki"
    # Absolute paths as in `cli._claude_hooks` (Claude Code runs the hook in the session directory).
    script = paths.claude_hook_script().absolute()
    try:
        document = claude_hooks.load_settings(paths.claude_settings_file())
    except claude_hooks.HooksError as exc:
        return Check(name, False, str(exc))
    present = claude_hooks.installed_events(document, claude_hooks.hook_command(script))
    missing = [event for event in claude_hooks.HOOK_EVENTS if event not in present]
    if missing:
        return Check(name, False, f"brak hooków: {', '.join(missing)} {HOOKS_HINT}")
    url = f"{api.client_url}{claude_hooks.HOOK_URL_PATH}"
    expected = claude_hooks.hook_script(paths.api_token_file().absolute(), url)
    if not _script_is_current(script, expected):
        return Check(name, False, f"skrypt {script} nieaktualny {HOOKS_HINT}")
    if shutil.which("curl") is None:
        return Check(name, False, "brak curl w PATH")
    return Check(name, True, f"{len(claude_hooks.HOOK_EVENTS)} hooków, skrypt {script}")


async def check_daemon(api: ApiConfig, token: str) -> Check:
    name = "API daemona"
    url = api.client_url
    headers = {"Authorization": f"Bearer {token}"}
    timeout = aiohttp.ClientTimeout(total=API_TIMEOUT_S)
    try:
        async with (
            aiohttp.ClientSession(headers=headers, timeout=timeout) as http,
            http.get(f"{url}/api/v1/state") as response,
        ):
            if response.status != 200:
                return Check(name, False, f"HTTP {response.status}")
            body = await response.json()
    except TimeoutError:
        return Check(name, False, f"{url}: brak odpowiedzi w {API_TIMEOUT_S:g} s")
    except aiohttp.ClientError as exc:
        return Check(name, False, f"{url}: {exc}")
    except ValueError:
        return Check(name, False, f"{url}: odpowiedź nie jest poprawnym JSON-em")
    try:
        state, detection = _session_and_detection(body)
    except (LookupError, TypeError, AttributeError):
        return Check(name, False, f"{url}: odpowiedź spoza protokołu zerknij")
    if detection:
        sources = ", ".join(f"{source}={status}" for source, status in detection.items())
    else:
        sources = "brak aktualnych danych"
    ok = state not in ("unknown", "?") and bool(detection) and set(detection.values()) == {"ok"}
    return Check(name, ok, f"{url}, sesja: {state}, wykrywanie blokady: {sources}")


async def _fetch_state(api: ApiConfig, token: str) -> Any | None:
    """Response of `/api/v1/state` or None when the daemon does not answer correctly.

    An API problem is already reported by `check_daemon`, so the checks based on `health` simply
    stay silent.
    """
    headers = {"Authorization": f"Bearer {token}"}
    timeout = aiohttp.ClientTimeout(total=API_TIMEOUT_S)
    try:
        async with (
            aiohttp.ClientSession(headers=headers, timeout=timeout) as http,
            http.get(f"{api.client_url}/api/v1/state") as response,
        ):
            if response.status != 200:
                return None
            return await response.json()
    except (TimeoutError, aiohttp.ClientError, ValueError):
        return None


async def check_extensions(api: ApiConfig, token: str) -> list[Check]:
    """Entry for an extension from the daemon's `health.extensions` (spec §4.4, §5.4).

    Empty list when the daemon does not answer, the response is outside the protocol or `health` is
    not current (`ok`): an API problem is already reported by `check_daemon`.
    """
    body = await _fetch_state(api, token)
    if body is None:
        return []
    try:
        return _extension_checks(body)
    except (LookupError, TypeError, AttributeError, ValueError):
        return []


async def check_display_usb(
    api: ApiConfig, token: str, *, serial: SerialPorts | None
) -> list[Check]:
    """The "USB display" line from `health.display_usb` (ESP display plan, D5).

    Empty list in the same cases as `check_extensions`. Without `serial` no port is shown.
    """
    body = await _fetch_state(api, token)
    if body is None:
        return []
    try:
        return [_display_usb_check(body, serial)]
    except (LookupError, TypeError, AttributeError, ValueError):
        return []


def _display_usb_check(body: Any, serial: SerialPorts | None) -> Check:
    health = body["topics"]["health"]
    if health["status"] != "ok":
        raise ValueError("health nieaktualny")
    entry = DisplayUsbHealth.model_validate(health["data"]["display_usb"])
    name = "ekran USB"
    # `port` and `firmware` come from the daemon's response and reach the terminal: only a known
    # shape (without serial ports on the platform, none).
    port = MISSING
    if entry.port and serial is not None and serial.looks_like_port(entry.port):
        port = entry.port
    if entry.problem == "permission":
        # With `connected` the `port` field is the port of the connected board, not the one without
        # access.
        shown = port if entry.state != "connected" else MISSING
        return Check(name, False, f"brak dostępu do portu {shown}: reguła udev z docs/setup.md")
    if entry.problem == "version":
        return Check(name, False, "płytka z niezgodną wersją łącza: wgraj aktualny firmware")
    if entry.state == "disabled":
        return Check(name, True, "wyłączony (display_usb.enabled: false)")
    if entry.state == "searching":
        return Check(name, True, "brak podłączonej płytki")
    detail = f"podłączony: {port}, firmware {safe_firmware(entry.firmware) or MISSING}"
    if entry.since is not None:
        detail += f", od {entry.since.astimezone(TZ).strftime('%H:%M')}"
    return Check(name, True, detail)


def _extension_checks(body: Any) -> list[Check]:
    health = body["topics"]["health"]
    if health["status"] != "ok":
        return []
    checks = []
    for name, entry in sorted(health["data"]["extensions"].items()):
        label = f"rozszerzenie {name}"
        if entry["connected"]:
            checks.append(Check(label, True, f"połączone, wersja {entry['version']}"))
            continue
        since = datetime.fromisoformat(entry["since"]).astimezone(TZ).strftime("%Y-%m-%d %H:%M")
        detail = f"niepołączone od {since}; instrukcja: docs/setup.md"
        checks.append(Check(label, False, detail))
    return checks


def _session_and_detection(body: Any) -> tuple[str, dict[str, str]]:
    """Session state and `health.session_detection` from `/api/v1/state`.

    The bus checks above run in the terminal's environment, and the service in the `systemd --user`
    manager's environment, so only the daemon's own `health` tells whether lock detection works in
    the daemon itself. A `health` restored from the previous run (`stale`) is not current, so only
    `ok` counts. A response outside the protocol gives LookupError, TypeError or AttributeError.
    """
    topics = body["topics"]
    session = topics["session"]["data"] or {}
    health = topics["health"]
    detection = health["data"]["session_detection"] if health["status"] == "ok" else {}
    return str(session.get("state", "?")), {str(k): str(v) for k, v in detection.items()}


def _module_line(module: Module[Any, Any]) -> str:
    return f"moduł {module.id}"


async def _run_module_checks(
    module: Module[Any, Any], checks: Iterable[DoctorCheck]
) -> list[Check]:
    results: list[Check] = []
    for check in checks:
        try:
            results.extend(await check())
        except Exception as exc:
            results.append(
                Check(_module_line(module), False, f"błąd kontroli: {type(exc).__name__}")
            )
    return results


async def module_checks(
    config: Config,
    secrets: Secrets | None,
    platform: Platform,
    modules: Sequence[Module[Any, Any]],
    *,
    options: Collection[str] = (),
) -> tuple[list[Check], list[Check]]:
    """Checks of the modules in registry order; a module that does not run gives one line.

    Returns the regular checks and, separately, the `optional_checks` named in `options` (in
    registry order, then option order). Enabled modules are built as in the daemon, on an
    in-memory database and core objects that never start; their resources are closed afterwards.
    """
    if not modules:
        return [], []
    resolution = resolve(modules, config, platform)
    clock = SystemClock()
    db = Database(None)
    store = StateStore(db, clock)
    events = EventBus(clock)
    seen = SeenStore(db)
    supervisor = Supervisor(store, events, clock)
    registry = ActionRegistry()
    clients: list[httpx.AsyncClient] = []
    building: list[Module[Any, Any]] = []

    def http() -> httpx.AsyncClient:
        client = make_http_client()
        clients.append(client)
        return client

    def context(
        module: Module[Any, Any], services: Mapping[ServiceKey[Any], object]
    ) -> ModuleContext[Any, Any]:
        building.append(module)
        section = config.section(module.section)
        assert section is not None  # `resolve` disables a module without its section
        return ModuleContext(
            config=section,
            secrets=None if secrets is None else secrets.section(module.section),
            max_items=config.api.max_items,
            clock=clock,
            store=store,
            events=events,
            seen=seen,
            registry=registry,
            supervisor=supervisor,
            db=db,
            platform=platform,
            http=http,
            mask=masker.add,
            unmask=masker.remove,
            services=services,
        )

    lines: dict[str, list[Check]] = {
        disabled.module.id: [Check(_module_line(disabled.module), disabled.ok, disabled.reason)]
        for disabled in resolution.disabled
    }
    optional: dict[str, list[Check]] = {}
    built: list[BuiltModule] = []  # also what got built before a failure, to check and close
    try:
        try:
            build_modules(resolution, context, into=built)
        except Exception as exc:
            failed = building[-1]
            detail = (
                str(exc)
                if isinstance(exc, ModuleConfigError)
                else f"błąd budowy: {type(exc).__name__}"
            )
            lines[failed.id] = [Check(_module_line(failed), False, detail)]
            done = {item.module.id for item in built}
            for module in resolution.enabled:
                if module.id not in lines and module.id not in done:
                    lines[module.id] = [
                        Check(_module_line(module), False, f"pominięto: błąd modułu {failed.id}")
                    ]
        for item in built:
            lines[item.module.id] = await _run_module_checks(item.module, item.parts.checks)
        for item in built:
            wanted = [
                item.parts.optional_checks[option]
                for option in options
                if option in item.parts.optional_checks
            ]
            optional[item.module.id] = await _run_module_checks(item.module, wanted)
    finally:
        for item in reversed(built):
            for closer in reversed(item.parts.closers):
                try:
                    result = closer()
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    pass  # doctor reports checks, not cleanup
        for client in clients:
            try:
                await client.aclose()
            except Exception:
                pass
        db.close()
    return (
        [check for module in modules for check in lines.get(module.id, [])],
        [check for module in modules for check in optional.get(module.id, [])],
    )


async def run_checks(
    *,
    discover_repos: bool = False,
    platform: Platform | None = None,
    modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES,
) -> list[Check]:
    platform = platform if platform is not None else current_platform()
    config_check, config = check_config()
    token_check, token = check_token()
    secrets_check, secrets = check_secrets(config)
    checks = [config_check, token_check, secrets_check]
    optional: list[Check] = []
    if platform.session_lock is not None:
        checks.extend(await platform.session_lock.diagnose())
    else:
        checks.append(Check("blokada", False, "Brak wykrywania blokady na tej platformie"))
    if config is not None:
        checks.append(await check_weather(config))
        checks.extend(await check_jira(config, secrets))
        checks.append(await check_dev_repo(config))
        checks.extend(await check_bitbucket(config, secrets))
        checks.extend(await google_checks(config))
        checks.append(await check_claude_usage(config))
        checks.append(await check_ccusage(config))
        checks.append(check_claude_hooks(config.api))
        checks.extend(await desktop_checks(config, secrets, platform))
        options = [DISCOVER_REPOS_OPTION] if discover_repos else []
        regular, optional = await module_checks(config, secrets, platform, modules, options=options)
        checks.extend(regular)
        if config.display_usb.enabled:
            if platform.serial is not None:
                checks.extend(await platform.serial.diagnose())
            else:
                checks.append(
                    Check("ekran USB", False, f"Brak {Capability.SerialPorts} na tej platformie")
                )
    if platform.service is not None:
        checks.extend(await platform.service.diagnose())
    else:
        checks.append(
            Check("usługa", False, f"Brak {Capability.ServiceInstaller} na tej platformie")
        )
    if token is not None:
        api = config.api if config else ApiConfig()
        checks.append(await check_daemon(api, token))
        checks.extend(await check_extensions(api, token))
        checks.extend(await check_display_usb(api, token, serial=platform.serial))
    if discover_repos:
        if config is None:
            checks.append(Check(DISCOVERY_NAME, False, "pominięto: błąd config.yaml"))
        else:
            checks.append(await check_repo_discovery(config, secrets))
    checks.extend(optional)  # the modules' checks for `--discover-repos`
    return checks


def print_checks(checks: list[Check]) -> int:
    for check in checks:
        mark = "✔" if check.ok else "✘"
        print(f"{mark} {check.name}: {check.detail}")
    return 0 if all(check.ok for check in checks) else 1
