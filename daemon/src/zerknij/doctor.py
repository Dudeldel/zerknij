"""`zerknij doctor` (spec §4.4): configuration and integration checks.

`doctor` writes nothing: not the config, token or database, nor Claude Code's `settings.json` or
hook script.
"""

import asyncio
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
from dbus_fast import BusType
from dbus_fast.aio import MessageBus

from zerknij import claude_hooks, paths
from zerknij.actions.branch import parse_bitbucket_remote, ticket_from_branch
from zerknij.api.auth import TokenFileError, read_api_token
from zerknij.config import ApiConfig, Config, ConfigError, load_config
from zerknij.core.clock import TZ, SystemClock
from zerknij.core.errors import SourceFailure
from zerknij.integrations import gnome_screensaver, logind
from zerknij.integrations.anthropic_usage import AnthropicUsageClient
from zerknij.integrations.bitbucket import BitbucketClient
from zerknij.integrations.ccusage import CcusageClient
from zerknij.integrations.claude_credentials import ensure_not_expired, read_credentials
from zerknij.integrations.dbus_util import CALL_TIMEOUT_S, DBusCallError, connect
from zerknij.integrations.git import GitError, current_branch, remote_url
from zerknij.integrations.http_client import make_http_client
from zerknij.integrations.jira import JiraClient, build_jql
from zerknij.integrations.openmeteo import OpenMeteoClient
from zerknij.secrets import Secrets, SecretsError, load_secrets
from zerknij.service_unit import UNIT_NAME
from zerknij.sources.claude_usage import UsageWindow, parse_usage
from zerknij.sources.clock import WEEKDAYS_SHORT_PL
from zerknij.sources.health import DisplayUsbHealth
from zerknij.sources.jira import find_unknown_statuses, format_unknown_statuses
from zerknij.sources.weather import parse_forecast
from zerknij.usblink.link import safe_firmware

# A hung bus, systemctl or daemon must not stop `doctor` from producing a result.
SYSTEMCTL_TIMEOUT_S = 5.0
API_TIMEOUT_S = 5.0
# Service state for which we suggest logs instead of installation (e.g. a restart loop).
DISCOVERY_NAME = "Bitbucket: repo z review (30 dni)"
DISCOVERY_DAYS = 30
DISCOVERY_CONCURRENCY = 4
SERVICE_STATES_WITH_LOGS = frozenset({"failed", "activating", "deactivating"})
MISSING = "—"
PORT_PATTERN = re.compile(r"/dev/ttyACM\d+")
# ModemManager and udev rules (ESP display plan, D5); tests replace both constants.
MODEMMANAGER_COMMAND = ("systemctl", "is-active", "ModemManager")
UDEV_RULE_DIRS = (
    Path("/etc/udev/rules.d"),
    Path("/run/udev/rules.d"),
    Path("/usr/lib/udev/rules.d"),
    Path("/lib/udev/rules.d"),
)
HOOKS_HINT = "(zerknij claude-hooks install)"


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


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
        detail = f"brak {path} (niepotrzebny: brak sekcji jira i bitbucket)"
        return Check(name, True, detail), secrets
    except OSError as exc:
        return Check(name, False, f"{path}: nie można odczytać pliku ({exc.strerror})"), None
    sections = ", ".join(secrets.sections()) or "brak"
    return Check(name, True, f"{path} ({mode:04o}, sekcje: {sections})"), secrets


async def _connect(bus_type: BusType) -> MessageBus:
    """Default bus `bus_type`; TimeoutError when it does not answer within `CALL_TIMEOUT_S`."""
    return await asyncio.wait_for(connect(None, bus_type), CALL_TIMEOUT_S)


async def check_logind(uid: int) -> Check:
    name = "blokada: logind"
    try:
        bus = await _connect(BusType.SYSTEM)
    except TimeoutError:
        return Check(name, False, f"szyna systemowa nie odpowiada w {CALL_TIMEOUT_S:g} s")
    except Exception as exc:
        return Check(name, False, f"brak szyny systemowej: {exc}")
    try:
        path = await logind.resolve_graphical_session(bus, uid)
        if path is None:
            return Check(name, False, "nie znaleziono sesji graficznej użytkownika")
        locked = await logind.locked_hint(bus, path)
        return Check(name, True, f"sesja {path}, LockedHint={locked}")
    except DBusCallError as exc:
        return Check(name, False, str(exc))
    finally:
        bus.disconnect()


async def check_gnome() -> Check:
    name = "blokada: GNOME ScreenSaver"
    try:
        bus = await _connect(BusType.SESSION)
    except TimeoutError:
        return Check(name, False, f"szyna sesji nie odpowiada w {CALL_TIMEOUT_S:g} s")
    except Exception as exc:
        return Check(name, False, f"brak szyny sesji: {exc}")
    try:
        active = await gnome_screensaver.get_active(bus)
        return Check(name, True, f"GetActive={active}")
    except DBusCallError as exc:
        return Check(name, False, str(exc))
    finally:
        bus.disconnect()


async def check_weather(config: Config) -> Check:
    if config.weather is None:
        return Check("pogoda", True, "wyłączona (brak sekcji weather)")
    async with make_http_client() as http:
        try:
            raw = await OpenMeteoClient(http).forecast(
                config.weather.latitude, config.weather.longitude
            )
            data = parse_forecast(raw, SystemClock().now())
        except SourceFailure as exc:
            return Check("pogoda", False, exc.message)
    return Check("pogoda", True, f"{data.temp_c:.1f} °C, {data.description}")


async def check_jira(config: Config, secrets: Secrets | None) -> list[Check]:
    """Status names from `jira.statuses` and one search (spec §7.4)."""
    if config.jira is None:
        return [Check("Jira", True, "wyłączona (brak sekcji jira)")]
    if secrets is None or secrets.jira is None:
        return [Check("Jira", False, "pominięto: brak poświadczeń z secrets.yaml")]
    jira = config.jira
    async with make_http_client() as http:
        client = JiraClient(http, api_url=jira.api_url, credentials=secrets.jira)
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
    if config.dev_repo is None:
        return Check(
            name, True, 'brak dev_repo w config.yaml (akcje branch.* i "@branch" niedostępne)'
        )
    try:
        branch = await current_branch(config.dev_repo)
    except GitError as exc:
        return Check(name, False, str(exc))
    ticket = ticket_from_branch(branch, config.branch.pattern) if branch else None
    try:
        remote = parse_bitbucket_remote(await remote_url(config.dev_repo))
    except GitError:  # no origin
        remote = None
    detail = f"{f'gałąź {branch}' if branch else 'odłączony HEAD'}, ticket {ticket or 'brak'}, "
    if remote is not None:
        return Check(name, True, f"{detail}origin: {remote.workspace}/{remote.repo}")
    detail += "origin poza Bitbucketem"
    if config.bitbucket is not None:
        return Check(name, False, f"{detail}; branch.open_pr nie zadziała")
    return Check(name, True, detail)


async def check_bitbucket(config: Config, secrets: Secrets | None) -> list[Check]:
    """One query for PRs to review in every repo from `bitbucket.repos` (spec §7.5)."""
    if config.bitbucket is None:
        return [Check("Bitbucket", True, "wyłączony (brak sekcji bitbucket)")]
    if secrets is None or secrets.bitbucket is None:
        return [Check("Bitbucket", False, "pominięto: brak poświadczeń z secrets.yaml")]
    bitbucket = config.bitbucket
    async with make_http_client() as http:
        client = BitbucketClient(http, credentials=secrets.bitbucket)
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
    if config.bitbucket is None:
        return Check(name, False, "pominięto: brak sekcji bitbucket w config.yaml")
    if secrets is None or secrets.bitbucket is None:
        return Check(name, False, "pominięto: brak poświadczeń z secrets.yaml")
    bitbucket = config.bitbucket
    since = (now or datetime.now(UTC)).astimezone(UTC) - timedelta(days=DISCOVERY_DAYS)
    limit = asyncio.Semaphore(DISCOVERY_CONCURRENCY)
    async with make_http_client() as http:
        client = BitbucketClient(http, credentials=secrets.bitbucket)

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
        credentials = read_credentials(config.claude.credentials_file)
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
        stats = await CcusageClient(config.claude.ccusage_command).stats(SystemClock().now().date())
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


def check_service() -> Check:
    name = "usługa systemd"
    if shutil.which("systemctl") is None:
        return Check(name, False, "brak systemctl")
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", UNIT_NAME],
            capture_output=True,
            text=True,
            check=False,
            timeout=SYSTEMCTL_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return Check(name, False, f"systemctl nie odpowiada w {SYSTEMCTL_TIMEOUT_S:g} s")
    state = result.stdout.strip() or "unknown"
    detail = f"{UNIT_NAME}: {state}"
    if state in SERVICE_STATES_WITH_LOGS:
        detail += " (logi: journalctl --user -u zerknij)"
    elif state != "active":
        detail += " (instalacja: zerknij install-service)"
    return Check(name, state == "active", detail)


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


async def check_display_usb(api: ApiConfig, token: str) -> list[Check]:
    """The "USB display" line from `health.display_usb` (ESP display plan, D5).

    Empty list in the same cases as `check_extensions`.
    """
    body = await _fetch_state(api, token)
    if body is None:
        return []
    try:
        return [_display_usb_check(body)]
    except (LookupError, TypeError, AttributeError, ValueError):
        return []


def _display_usb_check(body: Any) -> Check:
    health = body["topics"]["health"]
    if health["status"] != "ok":
        raise ValueError("health nieaktualny")
    entry = DisplayUsbHealth.model_validate(health["data"]["display_usb"])
    name = "ekran USB"
    # `port` and `firmware` come from the daemon's response and reach the terminal: only a known
    # shape.
    port = entry.port if entry.port and PORT_PATTERN.fullmatch(entry.port) else MISSING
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


def modemmanager_active(command: Sequence[str] | None = None) -> bool:
    """Whether `systemctl is-active ModemManager` says `active` (no program or an error: no)."""
    argv = list(MODEMMANAGER_COMMAND if command is None else command)
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            timeout=SYSTEMCTL_TIMEOUT_S,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.stdout.strip() == "active"


def _has_ignore_rule(rule_dirs: Iterable[Path]) -> bool:
    for directory in rule_dirs:
        try:
            files = sorted(directory.glob("*.rules"))
        except OSError:
            continue
        for rules in files:
            try:
                lines = rules.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                text = line.strip()
                if not text.startswith("#") and "303a" in text and "ID_MM_DEVICE_IGNORE" in text:
                    return True
    return False


def check_modemmanager(
    rule_dirs: Iterable[Path] | None = None,
    *,
    is_active: Callable[[], bool] | None = None,
) -> Check:
    """ModemManager must not probe the board (303a): inactive or a udev rule skips it."""
    name = "ekran USB: ModemManager"
    active = modemmanager_active() if is_active is None else is_active()
    if not active:
        return Check(name, True, "nieaktywny")
    if _has_ignore_rule(UDEV_RULE_DIRS if rule_dirs is None else rule_dirs):
        return Check(name, True, "reguła udev obecna")
    return Check(name, False, "ModemManager może sondować płytkę: brak reguły udev (docs/setup.md)")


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


async def run_checks(*, discover_repos: bool = False) -> list[Check]:
    config_check, config = check_config()
    token_check, token = check_token()
    secrets_check, secrets = check_secrets(config)
    checks = [
        config_check,
        token_check,
        secrets_check,
        await check_logind(os.getuid()),
        await check_gnome(),
    ]
    if config is not None:
        checks.append(await check_weather(config))
        checks.extend(await check_jira(config, secrets))
        checks.append(await check_dev_repo(config))
        checks.extend(await check_bitbucket(config, secrets))
        from zerknij.doctor_google import google_checks  # doctor_google imports Check

        checks.extend(await google_checks(config))
        checks.append(await check_claude_usage(config))
        checks.append(await check_ccusage(config))
        checks.append(check_claude_hooks(config.api))
        from zerknij.doctor_desktop import desktop_checks  # doctor_desktop imports Check

        checks.extend(await desktop_checks(config, secrets))
        if config.display_usb.enabled:
            checks.append(check_modemmanager())
    checks.append(check_service())
    if token is not None:
        api = config.api if config else ApiConfig()
        checks.append(await check_daemon(api, token))
        checks.extend(await check_extensions(api, token))
        checks.extend(await check_display_usb(api, token))
    if discover_repos:
        if config is None:
            checks.append(Check(DISCOVERY_NAME, False, "pominięto: błąd config.yaml"))
        else:
            checks.append(await check_repo_discovery(config, secrets))
    return checks


def print_checks(checks: list[Check]) -> int:
    for check in checks:
        mark = "✔" if check.ok else "✘"
        print(f"{mark} {check.name}: {check.detail}")
    return 0 if all(check.ok for check in checks) else 1
