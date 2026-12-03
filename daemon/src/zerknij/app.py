"""Assembling the daemon and its lifecycle (spec §4, §11)."""

import asyncio
import inspect
import sqlite3
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx
import structlog
from aiohttp import web

from zerknij import __version__, logging_setup, paths
from zerknij.actions.refresh import register_refresh
from zerknij.actions.session import register_session_actions
from zerknij.actions.settings import register_settings_actions
from zerknij.api import server as api_server
from zerknij.api.auth import TokenFileError
from zerknij.api.clients import ClientHub
from zerknij.api.media_art import MediaArt, media_art_routes
from zerknij.api.server import ApiServer
from zerknij.api.ui import ui_routes
from zerknij.catalog import full_catalog
from zerknij.config import Config
from zerknij.contracts.desktop import DESKTOP_SHELL
from zerknij.core.actions import ActionRegistry
from zerknij.core.clock import Clock, SystemClock
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.http import make_http_client
from zerknij.core.i18n import Message, Texts
from zerknij.core.loader import BuiltModule, Resolution, build_modules, resolve
from zerknij.core.modules import Module, ModuleConfigError, ModuleContext, ModuleParts, ServiceKey
from zerknij.core.privacy import PrivacyGate
from zerknij.core.seen import SeenStore
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.core.topics import TopicStatus
from zerknij.core.views import ViewPublisher
from zerknij.desktop_shell import DaemonDesktopShell, source_labels
from zerknij.hubs.base import ExtensionHub
from zerknij.i18n import core_catalog, load_texts
from zerknij.layout.source import LayoutSource
from zerknij.modules import BUILTIN_MODULES
from zerknij.platform import Capability, Platform, current_platform, processes
from zerknij.secrets import Secrets
from zerknij.settings import settings_routes
from zerknij.settings.access import LoginCodes, load_cookie_key
from zerknij.settings.api import SettingsApi
from zerknij.settings.status import StatusBoard
from zerknij.settings.wizard import WizardEnv
from zerknij.sources.clock import ClockSource
from zerknij.sources.health import (
    DaemonHealth,
    DisplayUsbHealth,
    ExtensionHealth,
    HealthSource,
    display_usb_disabled,
)
from zerknij.sources.session import SessionSource
from zerknij.usblink.flash import FirmwareFlasher
from zerknij.usblink.link import UsbDisplayLink

log = structlog.get_logger(__name__)

SHUTDOWN_TIMEOUT_S = 5.0


class StartupError(Exception):
    """The daemon cannot start (e.g. the port is taken); message readable by a human."""


class ModuleStartupError(StartupError):
    """A module's configuration or secrets are wrong (`ModuleConfigError`); exit code 2."""


class Daemon:
    def __init__(
        self,
        config: Config,
        *,
        token: str,
        db_path: Path | None,
        secrets: Secrets | None = None,
        clock: Clock | None = None,
        session_source: SessionSource | None = None,
        http_factory: Callable[[], httpx.AsyncClient] = make_http_client,
        extension_hubs: Sequence[ExtensionHub] = (),
        modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES,
        platform: Platform | None = None,
        state_dir: Path | None = None,
        config_path: Path | None = None,
        secrets_path: Path | None = None,
        request_stop: Callable[[], None] | None = None,
        request_restart: Callable[[], None] | None = None,
    ) -> None:
        """`request_stop` ends the daemon's run (`run_daemon` passes its stop event's `set`); a
        restart where the daemon must exit by itself calls it. `request_restart` ends the run and
        has it start again (a daemon outside the service restarting itself after a panel save);
        without it such a save asks the user to restart."""
        self.config = config
        # Random per daemon process: the panel tells a restarted daemon by it.
        self.instance = uuid.uuid4().hex
        self.platform = platform if platform is not None else current_platform()
        self.secrets = secrets or Secrets()
        if session_source is None and self.platform.session_lock is None:
            # Privacy depends on lock detection: no daemon without it.
            raise StartupError("Brak wykrywania blokady na tej platformie")
        if config.display_usb.enabled and self.platform.serial is None:
            raise StartupError(f"Brak {Capability.SerialPorts} na tej platformie")
        # Extension hubs (spec §4.1): before opening the database, so a repeated name leaves nothing
        # to clean up. Modules add their hubs (`_add_extension`) before `ApiServer` is created.
        self.extensions: dict[str, ExtensionHub] = {}
        for hub in extension_hubs:
            self._add_extension(hub)
        # The settings panel's cookie key: before the database, so a failure leaves nothing open.
        try:
            settings_key = load_cookie_key(state_dir or paths.state_dir())
        except TokenFileError as exc:
            raise StartupError(str(exc)) from exc
        # The installed bundle (its firmware for the board wizard), also before the database.
        try:
            bundle = paths.bundle()
        except paths.BundleError as exc:
            raise StartupError(exc.message) from exc
        self.clock = clock or SystemClock()
        try:
            self.db = Database(db_path)
        except (sqlite3.Error, OSError) as exc:
            raise StartupError(f"Nie można otworzyć bazy stanu {db_path}: {exc}") from exc
        self.store = StateStore(self.db, self.clock)
        self.events = EventBus(self.clock)
        self.seen = SeenStore(self.db)
        self.supervisor = Supervisor(self.store, self.events, self.clock)
        self.registry = ActionRegistry()
        self.catalog = full_catalog(modules)
        self.gate = PrivacyGate(
            show_counts=config.privacy.show_counts, policy=self.catalog.privacy()
        )
        self._http_factory = http_factory
        self._http_clients: list[httpx.AsyncClient] = []
        self._module_routes: list[web.RouteDef] = []
        self._built_so_far: list[BuiltModule] = []  # what `_release_now` closes on a failure
        if session_source is None:
            assert self.platform.session_lock is not None  # checked at the start of __init__
            session_source = SessionSource(self.clock, self.platform.session_lock)
        self.session = session_source
        # Core topics first: the store keeps registration order (the `hello` topic list).
        self.supervisor.add(self.session)
        self.supervisor.add(ClockSource(self.clock))
        # One-time panel login codes: from the API (`zerknij settings`), the `settings.open`
        # action and the desktop shell alike.
        self.login_codes = LoginCodes(self.clock)
        # The core service for desktop modules (the tray); only the daemon passes it in.
        self.desktop_shell = DaemonDesktopShell(
            config=config,
            token=token,
            launcher=self.platform.launcher,
            codes=self.login_codes,
            request_stop=request_stop or _no_stop,
            state_dir=state_dir or paths.state_dir(),
            labels=source_labels(modules),
        )
        try:
            self._add_modules(modules)
        except ModuleConfigError as exc:
            self._release_now()
            raise ModuleStartupError(str(exc)) from exc
        except BaseException:
            self._release_now()
            raise
        register_session_actions(self.registry, self.session)
        register_settings_actions(
            self.registry, config=config, codes=self.login_codes, launcher=self.platform.launcher
        )
        # Views of module topics (layouts spec §6): registered after the module topics, before
        # `health`, and kept in step with their sources from here on (also through `restore`).
        self.views = ViewPublisher(self.store, self.catalog, self.registry, clock=self.clock)
        # The layout reads the registered topics, views included: after both, before `health`.
        # A layout-only save of the settings panel reloads it (`reload_layout` below).
        self.layout_source = LayoutSource(config.layout, self.catalog, self.store, config.carousel)
        self.supervisor.add(self.layout_source)

        daemon_info = DaemonHealth(version=__version__, started_at=self.clock.now())
        self.supervisor.add(
            HealthSource(
                self.store,
                self.session.detection_status,
                daemon_info,
                extensions=self._extensions_health,
                display_usb=self._display_usb_health,
            )
        )

        register_refresh(self.registry, self.supervisor)

        self.hub = ClientHub(self.store, self.events, self.gate, self.registry, version=__version__)
        # Cover art: one `MediaArt` for the HTTP route and the USB link (shared memory of the last
        # cover).
        self.media_art = MediaArt(
            self.new_http_client(),
            self._media_art_url,
            local_art=None if self.platform.media is None else self._platform_art,
        )
        # USB display (ESP display plan, D4): a daemon task alongside the server, not a source.
        self.usb_link: UsbDisplayLink | None = None
        if config.display_usb.enabled:
            assert self.platform.serial is not None  # checked at the start of __init__
            self.usb_link = UsbDisplayLink(
                self.hub, self.media_art, serial=self.platform.serial, clock=self.clock
            )
        # The installer's firmware for the board wizard (installer plan, I4): only in an installed
        # bundle that carries an image, and with serial ports to flash it through.
        self.flasher: FirmwareFlasher | None = None
        if bundle is not None and bundle.firmware is not None and self.platform.serial is not None:
            self.flasher = FirmwareFlasher(
                bundle.firmware, python=bundle.python, link=self.usb_link, clock=self.clock
            )
        self.settings_api = SettingsApi(
            modules=modules,
            catalog=self.catalog,
            topic_state=self._topic_status,
            config=config,
            resolution=self.resolution,
            built=[built.module.id for built in self.built],
            registry=self.registry,
            service=self.platform.service,
            config_path=config_path or paths.config_file(),
            secrets_path=secrets_path or paths.secrets_file(),
            instance=self.instance,
            request_stop=request_stop or _no_stop,
            request_restart=request_restart,
            status=StatusBoard(
                modules=modules,
                resolution=self.resolution,
                built=self.built,
                platform=self.platform,
                clock=self.clock,
                config_path=config_path or paths.config_file(),
                secrets_path=secrets_path or paths.secrets_file(),
                token_path=paths.api_token_file(),
            ),
            wizard_env=WizardEnv(
                http=self.new_http_client,
                platform=self.platform,
                services=self.services,
                store=self.store,
                clock=self.clock,
                client_url=config.api.client_url,
                language=config.ui.language,
                secrets=self.secrets.section,
                config=config.section,
                state=self._setup_state,
                disabled=self._disabled_reason,
            ),
            firmware=self.flasher is not None,
            reload_layout=self.layout_source.reload,
        )
        self.server = ApiServer(
            self.hub,
            host=config.api.host,
            port=config.api.port,
            token=token,
            extra_routes=[
                *(route for hub in self.extensions.values() for route in hub.routes()),
                *ui_routes(config.ui.dir / "index.html" if config.ui.dir else None),
                *media_art_routes(self.media_art, self.hub.active),
                *self._module_routes,
                *settings_routes(
                    key=settings_key,
                    clock=self.clock,
                    texts=Texts(config.ui.language, core_catalog(config.ui.language)),
                    listen_host=config.api.host,
                    api=self.settings_api,
                    codes=self.login_codes,
                ),
            ],
        )
        self._started = False

    def _add_modules(self, modules: Sequence[Module[Any, Any]]) -> None:
        """Resolves and builds the modules, then wires what they returned (spec: loader).

        Topics are registered in registry order, each module's in its manifest order, whether
        the module is built or disabled: the `hello` topic list does not depend on the config.
        """
        self.resolution: Resolution = resolve(modules, self.config, self.platform)
        self.built: tuple[BuiltModule, ...] = build_modules(
            self.resolution,
            self._module_context,
            into=self._built_so_far,
            core_services={DESKTOP_SHELL: self.desktop_shell},
        )
        # Every built module's services (`Daemon.services`).
        self.services: Mapping[ServiceKey[Any], object] = {
            key: service for built in self.built for key, service in built.parts.services.items()
        }
        # A topic's `disabled` reason is Polish text on the wire (the core catalog is enough: the
        # reasons are core codes).
        texts = load_texts("pl", ())
        reasons = {
            disabled.module.id: texts.render(disabled.reason)
            for disabled in self.resolution.disabled
        }
        parts_of = {built.module.id: built.parts for built in self.built}
        for module in modules:
            parts = parts_of.get(module.id)
            # One source per declared topic at most (`_check_parts` in the loader).
            sources = {} if parts is None else {source.topic: source for source in parts.sources}
            for topic in module.topics:
                if (source := sources.pop(topic.name, None)) is not None:
                    self.supervisor.add(source)
                    continue
                if parts is None:
                    reason: str | None = reasons[module.id]
                else:
                    reason = parts.disabled_topics.get(topic.name)
                self.store.register(topic.name, disabled_reason=reason, volatile=topic.volatile)
            if parts is not None:
                for hub in parts.hubs:
                    self._add_extension(hub)
                self._module_routes.extend(parts.routes)

    def _module_context(
        self, module: Module[Any, Any], services: Mapping[ServiceKey[Any], object]
    ) -> ModuleContext[Any, Any]:
        section = self.config.section(module.section)
        assert section is not None  # `resolve` disables a module without its section
        return ModuleContext(
            config=section,
            secrets=self.secrets.section(module.section),
            max_items=self.config.api.max_items,
            clock=self.clock,
            store=self.store,
            events=self.events,
            seen=self.seen,
            registry=self.registry,
            supervisor=self.supervisor,
            db=self.db,
            platform=self.platform,
            http=self.new_http_client,
            mask=logging_setup.masker.add,
            unmask=logging_setup.masker.remove,
            services=services,
            client_url=self.config.api.client_url,
        )

    def _add_extension(self, hub: ExtensionHub) -> None:
        if hub.name in self.extensions:
            raise ValueError(f"Powtórzona nazwa huba rozszerzenia: {hub.name}")
        self.extensions[hub.name] = hub

    def module(self, module_id: str) -> ModuleParts:
        """Parts of a built module; `KeyError` when it is not built (disabled or unknown)."""
        for built in self.built:
            if built.module.id == module_id:
                return built.parts
        raise KeyError(module_id)

    def _setup_state(self, owner: str) -> object | None:
        """What a wizard's handlers get: the firmware flasher for the board wizard (the core key
        `display_usb`), the `setup_state` of a built module, or None when it does not run."""
        if owner == "display_usb":
            return self.flasher
        try:
            return self.module(owner).setup_state
        except KeyError:
            return None

    def _topic_status(self, topic: str) -> TopicStatus | None:
        """A registered topic's status in the store, or None when it is not registered."""
        state = self.store.get(topic)
        return None if state is None else state.status

    def _disabled_reason(self, module_id: str) -> Message | None:
        """Why a module does not run (the loader's reason), or None when it is built."""
        for disabled in self.resolution.disabled:
            if disabled.module.id == module_id:
                return disabled.reason
        return None

    def _extensions_health(self) -> dict[str, ExtensionHealth]:
        """State of the hubs at the time the `health` topic is built (the order in which hubs
        were added does not matter).
        """
        return {name: hub.health() for name, hub in self.extensions.items()}

    def _display_usb_health(self) -> DisplayUsbHealth:
        """State of the USB display at the time the `health` topic is built (`disabled` without
        the link).
        """
        return display_usb_disabled() if self.usb_link is None else self.usb_link.health()

    def _media_art_url(self) -> str | None:
        """Cover-art address from the `media` topic (`MediaData.art_url`), from the store (after
        startup also restored from the database).
        """
        state = self.store.get("media")
        value = None if state is None or state.data is None else state.data.get("art_url")
        return value if isinstance(value, str) else None

    async def _platform_art(self, art_url: str) -> tuple[bytes, str]:
        """Art the platform holds (`MediaControl.art`); only used when the platform has `media`."""
        media = self.platform.media
        assert media is not None
        return await media.art(art_url)

    def new_http_client(self) -> httpx.AsyncClient:
        """Own HTTP client for one integration (spec §11); `_release` closes all of them.

        Clients already closed by their user (e.g. one per check run) are forgotten here, so the
        list does not grow with every run.
        """
        client = self._http_factory()
        self._http_clients = [kept for kept in self._http_clients if not kept.is_closed]
        self._http_clients.append(client)
        return client

    async def start(self) -> None:
        """Restoring state, API, sources (spec §11). An API error is a StartupError after cleanup.

        Only once: cleanup after a failed second start would shut down the running daemon.
        """
        if self._started:
            raise RuntimeError("Daemon.start() można wywołać tylko raz")
        self._started = True
        self.store.restore()
        try:
            for built in self.built:
                for hook in built.parts.on_start:
                    hook()
        except BaseException:
            await self._close_modules()
            await self._release()
            raise
        try:
            await self.server.start()
        except OSError as exc:
            await self._close_modules()
            await self._release()
            listen = self.config.api.listen
            raise StartupError(
                f"Nie można uruchomić API na {listen}: {exc.strerror or exc}"
            ) from exc
        self.supervisor.start()
        if self.usb_link is not None:
            self.usb_link.start()  # after the API starts (ESP display plan, D4)
        log.info(
            "daemon_started",
            version=__version__,
            host=self.config.api.host,
            port=self.server.bound_port,
        )

    async def stop(self) -> None:
        # A restart still waiting after a panel save is not needed: the daemon is stopping.
        await self.settings_api.close()
        self.session.mark_logging_out()
        # Hubs close in parallel with the server (extensions get 1001): the §11 budget is unchanged.
        # `eager_start`: the server's `close_all` starts synchronously as before (clients get the
        # last snapshot and 4001 before the forwarders send anything else).
        loop = asyncio.get_running_loop()
        server_stop = asyncio.Task(self.server.stop(), loop=loop, eager_start=True)
        # The USB link in parallel (≤ server.STOP_MAX_S): the board gets a snapshot without content
        # and `end(4001)` from `close_all` or from the link itself when `close_all` is waiting for
        # the board. A flash still running too: cancelled at once, esptool killed and the link
        # resumed (≤ flash.CLOSE_WAIT_S, within server.STOP_MAX_S). Module `on_stop` hooks (e.g.
        # the macros' engine, ≤ its CLOSE_TIMEOUT_S) also in parallel, before the sources: the §11
        # budget is unchanged.
        hooks = [(built.module.id, hook) for built in self.built for hook in built.parts.on_stop]
        hubs = list(self.extensions.values())
        results = await asyncio.gather(
            server_stop,
            self._close_usb_link(),
            self._close_flasher(),
            *(hub.close() for hub in hubs),
            *(_await_hook(hook) for _, hook in hooks),
            return_exceptions=True,
        )
        server_result, usb_result, flasher_result, *rest = results
        hub_results, hook_results = rest[: len(hubs)], rest[len(hubs) :]
        if isinstance(usb_result, Exception):
            log.warning("usb_display_close_failed", error=type(usb_result).__name__)
        if isinstance(flasher_result, Exception):
            log.warning("firmware_flash_close_failed", error=type(flasher_result).__name__)
        for result in hub_results:
            if isinstance(result, Exception):
                log.warning("extension_close_failed", error=type(result).__name__)
        for (module_id, _), result in zip(hooks, hook_results, strict=True):
            if isinstance(result, Exception):
                log.warning("module_stop_failed", module=module_id, error=type(result).__name__)
        if isinstance(server_result, BaseException):
            raise server_result  # as before: a server error interrupts the stop
        await self.supervisor.stop()
        await self._close_modules()
        await self._release()
        log.info("daemon_stopped")

    async def _close_modules(self) -> None:
        await _close_built(self.built)

    async def _close_usb_link(self) -> None:
        if self.usb_link is not None:
            await self.usb_link.close()

    async def _close_flasher(self) -> None:
        """A flash still running is cancelled at once: esptool killed, the link resumed (it waits
        at most `flash.CLOSE_WAIT_S`); none starts after this."""
        if self.flasher is not None:
            await self.flasher.aclose()

    async def _release(self) -> None:
        """Closes the integration HTTP clients and SQLite; an error of one client does not hold
        up the rest.
        """
        await _close_http_clients(self._http_clients)
        self.db.close()

    def _release_now(self) -> None:
        """`_close_modules` and `_release` for a failed construction, which cannot await.

        One coroutine runs the closers of the modules built so far (reverse build order, each
        awaited when it returns an awaitable), then closes the HTTP clients, then SQLite. Inside
        a running loop it starts eagerly, so the work up to the first suspension (sync closers,
        an unused client) is done before this returns; without a loop it runs in a fresh one.
        """
        built, self._built_so_far = self._built_so_far, []
        clients, self._http_clients = self._http_clients, []
        release = _release_after_failure(built, clients, self.db)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(release)
            return
        task = asyncio.Task(release, loop=loop, eager_start=True)
        if not task.done():
            _pending_closes.add(task)
            task.add_done_callback(_pending_closes.discard)


async def _await_hook(hook: Callable[[], Awaitable[None]]) -> None:
    """Calls the hook inside the coroutine, so that a synchronous raise is gathered too.

    Bounded by the server's own limit, so a hanging hook does not stretch the §11 budget.
    """
    async with asyncio.timeout(api_server.STOP_MAX_S):
        await hook()


# Strong references to closes that did not finish eagerly (a bare task may be garbage collected).
_pending_closes: set[asyncio.Task[None]] = set()


async def _close_built(built: Sequence[BuiltModule]) -> None:
    """Module closers in reverse build order; a failing one does not hold up the rest."""
    for item in reversed(built):
        for closer in reversed(item.parts.closers):
            try:
                result = closer()
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                log.warning("module_close_failed", module=item.module.id, error=type(exc).__name__)


async def _release_after_failure(
    built: Sequence[BuiltModule], clients: Sequence[httpx.AsyncClient], db: Database
) -> None:
    """The body of `Daemon._release_now`: module closers, HTTP clients, then the database."""
    try:
        await _close_built(built)
        await _close_http_clients(clients)
    finally:
        db.close()


async def _close_http_clients(clients: Sequence[httpx.AsyncClient]) -> None:
    for client in clients:
        try:
            await client.aclose()
        except Exception:
            log.warning("http_client_close_failed", exc_info=True)


def _no_stop() -> None:
    log.warning("stop_request_ignored")  # a `Daemon` without `request_stop` (tests, tools)


async def run_daemon(
    config: Config, *, token: str, secrets: Secrets, db_path: Path, state_dir: Path
) -> bool:
    """Runs until it is asked to stop (SIGTERM or SIGINT; Ctrl+C or Ctrl+Break on Windows), or
    until a panel save restarts it (True: the caller starts the daemon again,
    `processes.reexec()`). When it cannot start, it raises StartupError."""
    stop = asyncio.Event()
    restart = False

    def request_restart() -> None:
        nonlocal restart
        restart = True
        stop.set()

    daemon = Daemon(
        config,
        token=token,
        db_path=db_path,
        secrets=secrets,
        state_dir=state_dir,
        request_stop=stop.set,
        request_restart=request_restart if processes.can_reexec() else None,
    )
    processes.install_stop_handlers(asyncio.get_running_loop(), stop.set)
    await daemon.start()
    await stop.wait()
    try:
        await asyncio.wait_for(daemon.stop(), timeout=SHUTDOWN_TIMEOUT_S)
    except TimeoutError:
        log.error("shutdown_timeout", timeout_s=SHUTDOWN_TIMEOUT_S)
    return restart
