"""`zerknij doctor` (spec §4.4): configuration and integration checks.

`doctor` writes nothing: not the config, token or database, nor Claude Code's `settings.json` or
hook script.
"""

import inspect
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

import aiohttp
import httpx

from zerknij import paths
from zerknij.api.auth import TokenFileError, read_api_token
from zerknij.config import ApiConfig, Config, ConfigError, load_config
from zerknij.core.actions import ActionRegistry
from zerknij.core.checks import Check
from zerknij.core.clock import TZ, SystemClock
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.http import make_http_client
from zerknij.core.loader import BuiltModule, Resolution, build_modules, resolve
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
from zerknij.logging_setup import masker
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.atlassian import DISCOVERY_NAME
from zerknij.platform import Capability, Platform, current_platform, private_files
from zerknij.platform.serial import SerialPorts
from zerknij.secrets import Secrets, SecretsError, load_secrets
from zerknij.sources.health import DisplayUsbHealth
from zerknij.usblink.link import safe_firmware

# A hung daemon must not stop `doctor` from producing a result.
API_TIMEOUT_S = 5.0
# The key of a module's `optional_checks` run by `--discover-repos`.
DISCOVER_REPOS_OPTION = "discover-repos"
MISSING = "—"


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
    """`secrets.yaml` (spec §4.3): owner-only (mode 0600) and the sections required by the
    config.
    """
    name = "sekrety"
    if config is None:
        return Check(name, False, "pominięto: błąd config.yaml"), None
    path = paths.secrets_file()
    try:
        secrets = load_secrets(path, config)
        permissions = private_files.describe(path, padded=True)
    except SecretsError as exc:
        return Check(name, False, str(exc)), None
    except FileNotFoundError:
        detail = f"brak {path} (niepotrzebny: żadna sekcja config.yaml go nie wymaga)"
        return Check(name, True, detail), secrets
    except OSError as exc:
        return Check(name, False, f"{path}: nie można odczytać pliku ({exc.strerror})"), None
    sections = ", ".join(_present_secrets(secrets)) or "brak"
    return Check(name, True, f"{path} ({permissions}, sekcje: {sections})"), secrets


def _present_secrets(secrets: Secrets) -> list[str]:
    """`section.field` of every secret present in the file."""
    return [
        f"{section_id}.{field}"
        for section_id, model in secrets.sections.items()
        for field in type(model).model_fields
        if getattr(model, field) is not None
    ]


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


def _skipped_without_secrets(resolution: Resolution, config: Config) -> dict[str, str]:
    """Enabled modules not built because secrets.yaml failed to load, with the reason.

    A module is skipped when its configured section requires secrets (`required_secrets`); a
    module that requires a service of a skipped one is skipped too (in build order).
    """
    skipped: dict[str, str] = {}
    providers: dict[ServiceKey[Any], str] = {}
    for module in resolution.enabled:
        spec = module.section
        section = config.section(spec)
        if (
            spec.secrets_model is not None
            and section is not None
            and spec.required_secrets(section)
        ):
            skipped[module.id] = "pominięto: błąd secrets.yaml"
        else:
            blocking = next((providers[key] for key in module.requires if key in providers), None)
            if blocking is not None:
                skipped[module.id] = f"pominięto: błąd modułu {blocking}"
        if module.id in skipped:
            providers.update(dict.fromkeys(module.provides, module.id))
    return skipped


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
    Without secrets (`secrets is None`: secrets.yaml failed to load) a module whose configured
    section requires secrets is not built and gives one line, as a module without its section.
    """
    if not modules:
        return [], []
    resolution = resolve(modules, config, platform)
    skipped = _skipped_without_secrets(resolution, config) if secrets is None else {}
    resolution = Resolution(
        enabled=tuple(m for m in resolution.enabled if m.id not in skipped),
        disabled=resolution.disabled,
    )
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
            client_url=config.api.client_url,
        )

    lines: dict[str, list[Check]] = {
        disabled.module.id: [Check(_module_line(disabled.module), disabled.ok, disabled.reason)]
        for disabled in resolution.disabled
    }
    lines.update(
        {
            module.id: [Check(_module_line(module), False, skipped[module.id])]
            for module in modules
            if module.id in skipped
        }
    )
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
        # Module checks (registry order, `weather` first, `macros` last) right after lock
        # detection, then the USB display.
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
    log_file = paths.log_file()
    if log_file is not None:
        checks.append(Check("logi", True, str(log_file)))
    if token is not None:
        api = config.api if config else ApiConfig()
        checks.append(await check_daemon(api, token))
        checks.extend(await check_extensions(api, token))
        checks.extend(await check_display_usb(api, token, serial=platform.serial))
    if discover_repos and config is None:
        # Without a config no module is built, so the discovery says why it did not run.
        checks.append(Check(DISCOVERY_NAME, False, "pominięto: błąd config.yaml"))
    checks.extend(optional)  # the modules' checks for `--discover-repos`
    return checks


def print_checks(checks: list[Check]) -> int:
    for check in checks:
        mark = "✔" if check.ok else "✘"
        print(f"{mark} {check.name}: {check.detail}")
    return 0 if all(check.ok for check in checks) else 1
