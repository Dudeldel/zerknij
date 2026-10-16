"""Assembling the daemon and its lifecycle (spec §4, §11)."""

import asyncio
import inspect
import signal
import sqlite3
from collections.abc import Awaitable, Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

import httpx
import structlog
from aiohttp import web

from zerknij import __version__, logging_setup, paths
from zerknij.actions.bitbucket import register_bitbucket_actions
from zerknij.actions.chat import register_chat_actions
from zerknij.actions.discord import register_discord_actions
from zerknij.actions.jira import register_jira_actions
from zerknij.actions.macros import register_macro_actions
from zerknij.actions.mail import register_mail_actions
from zerknij.actions.media import register_media_actions
from zerknij.actions.meet import register_meet_actions
from zerknij.actions.mic import register_mic_actions
from zerknij.actions.refresh import register_refresh
from zerknij.actions.session import register_session_actions
from zerknij.actions.tasks import register_tasks_actions
from zerknij.api import server as api_server
from zerknij.api.clients import ClientHub
from zerknij.api.hooks import claude_hook_routes
from zerknij.api.media_art import MediaArt, media_art_routes
from zerknij.api.server import ApiServer
from zerknij.api.ui import ui_routes
from zerknij.catalog import full_catalog
from zerknij.config import (
    ATLASSIAN_SECTION,
    CLAUDE_SECTION,
    DISCORD_SECTION,
    GOOGLE_SECTION,
    MACROS_SECTION,
    MAIL_SECTION,
    MEDIA_SECTION,
    AtlassianSection,
    Config,
    GoogleAccountName,
)
from zerknij.contracts.browser import BROWSER_TABS, MEET_JOIN, URL_OPENER
from zerknij.core.actions import ActionRegistry
from zerknij.core.clock import Clock, SystemClock
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.http import make_http_client
from zerknij.core.loader import (
    BuiltModule,
    Resolution,
    build_modules,
    missing_service_reason,
    resolve,
)
from zerknij.core.modules import Module, ModuleConfigError, ModuleContext, ModuleParts, ServiceKey
from zerknij.core.privacy import PrivacyGate, is_active
from zerknij.core.seen import SeenStore
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.hubs.base import ExtensionHub
from zerknij.hubs.mail import MailHub
from zerknij.integrations.anthropic_usage import AnthropicUsageClient
from zerknij.integrations.bitbucket import BitbucketClient
from zerknij.integrations.ccusage import CcusageClient
from zerknij.integrations.google_account import GoogleAccount
from zerknij.integrations.google_calendar import CalendarClient
from zerknij.integrations.google_chat import ChatClient
from zerknij.integrations.google_tasks import TasksClient
from zerknij.integrations.jira import JiraClient
from zerknij.macros.engine import MacroEngine
from zerknij.macros.standup import StandupMacro
from zerknij.macros.steps import (
    StepExecutor,
    StepsMacro,
    action_executor,
    branch_macros,
    browser_tabs_executor,
    launch_executor,
    tab_group_executor,
    terminal_executor,
    wait_executor,
)
from zerknij.modules import BUILTIN_MODULES
from zerknij.platform import Capability, Platform, current_platform
from zerknij.platform.launcher import AppLauncher
from zerknij.secrets import AtlassianSecrets, Secrets
from zerknij.sources.bitbucket import BitbucketSource
from zerknij.sources.calendar import CalendarSource
from zerknij.sources.chat import ChatSource
from zerknij.sources.claude_sessions import ClaudeSessionsSource
from zerknij.sources.claude_usage import ClaudeUsageSource
from zerknij.sources.clock import ClockSource
from zerknij.sources.discord import DiscordSource
from zerknij.sources.health import (
    DaemonHealth,
    DisplayUsbHealth,
    ExtensionHealth,
    HealthSource,
    display_usb_disabled,
)
from zerknij.sources.jira import JiraSource
from zerknij.sources.mail import MailSource
from zerknij.sources.media import MediaSource
from zerknij.sources.mic import MicSource
from zerknij.sources.session import SessionSource
from zerknij.sources.system import SystemSource
from zerknij.sources.tasks import TasksSource
from zerknij.usblink.link import UsbDisplayLink

log = structlog.get_logger(__name__)

SHUTDOWN_TIMEOUT_S = 5.0

T = TypeVar("T")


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
    ) -> None:
        self.config = config
        self.platform = platform if platform is not None else current_platform()
        self.secrets = secrets or Secrets()
        # Consistency of secrets with the config before opening the database and creating HTTP
        # clients: StartupError leaves nothing behind to clean up.
        # An absent atlassian section reads as one without jira, bitbucket and dev_repo.
        atlassian = config.section(ATLASSIAN_SECTION) or AtlassianSection()
        discord = config.section(DISCORD_SECTION)
        credentials = self.secrets.section(ATLASSIAN_SECTION) or AtlassianSecrets()
        jira_credentials = credentials.jira
        bitbucket_credentials = credentials.bitbucket
        if atlassian.jira is not None and jira_credentials is None:
            raise StartupError("Brak sekcji atlassian.jira w secrets.yaml")
        if atlassian.bitbucket is not None and bitbucket_credentials is None:
            raise StartupError("Brak sekcji atlassian.bitbucket w secrets.yaml")
        if session_source is None and self.platform.session_lock is None:
            # Privacy depends on lock detection: no daemon without it.
            raise StartupError("Brak wykrywania blokady na tej platformie")
        if self.platform.media is None:
            raise StartupError(f"Brak {Capability.MediaControl} na tej platformie")
        if self.platform.microphone is None:
            raise StartupError(f"Brak {Capability.Microphone} na tej platformie")
        if self.platform.launcher is None:
            raise StartupError(f"Brak {Capability.AppLauncher} na tej platformie")
        if self.platform.stats is None:
            raise StartupError(f"Brak {Capability.SystemStats} na tej platformie")
        if config.display_usb.enabled and self.platform.serial is None:
            raise StartupError(f"Brak {Capability.SerialPorts} na tej platformie")
        if discord is not None and self.platform.notifications is None:
            raise StartupError(f"Brak {Capability.NotificationMonitor} na tej platformie")
        # Extension hubs (spec §4.1): before opening the database, so a repeated name leaves nothing
        # to clean up. Modules and the M5 block add their hubs (`_add_extension`) before
        # `ApiServer` is created.
        self.extensions: dict[str, ExtensionHub] = {}
        for hub in extension_hubs:
            self._add_extension(hub)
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
        try:
            self._add_modules(modules)
        except ModuleConfigError as exc:
            self._release_now()
            raise ModuleStartupError(str(exc)) from exc
        except BaseException:
            self._release_now()
            raise
        self.launcher: AppLauncher = self.platform.launcher
        # The hand-wired Atlassian, Google and mail parts require the browser's `UrlOpener`, as
        # their modules will: with their section present and no opener, their topics are disabled
        # with the loader's reason.
        opener = self._service(URL_OPENER)
        atlassian_blocked = self._blocked(ATLASSIAN_SECTION.id, URL_OPENER)
        self.jira_client: JiraClient | None = None
        if atlassian_blocked is not None:
            self.store.register("jira", disabled_reason=atlassian_blocked)
        elif atlassian.jira is not None:
            assert opener is not None  # not blocked
            assert jira_credentials is not None  # checked at the start of __init__
            self.jira_client = JiraClient(
                self.new_http_client(), api_url=atlassian.jira.api_url, credentials=jira_credentials
            )
            self.supervisor.add(
                JiraSource(
                    self.jira_client,
                    atlassian.jira,
                    max_items=config.api.max_items,
                    seen=self.seen,
                    events=self.events,
                )
            )
            register_jira_actions(
                self.registry,
                client=self.jira_client,
                config=atlassian.jira,
                branch=atlassian.branch,
                dev_repo=atlassian.dev_repo,
                opener=opener,
                supervisor=self.supervisor,
            )
        else:
            self.store.register("jira", disabled_reason="Brak sekcji jira w config.yaml")
        self.bitbucket_client: BitbucketClient | None = None
        if atlassian_blocked is not None:
            self.store.register("bitbucket", disabled_reason=atlassian_blocked)
        elif atlassian.bitbucket is not None:
            assert bitbucket_credentials is not None  # checked at the start of __init__
            assert opener is not None  # not blocked
            self.bitbucket_client = BitbucketClient(
                self.new_http_client(), credentials=bitbucket_credentials
            )
            self.supervisor.add(
                BitbucketSource(
                    self.bitbucket_client,
                    atlassian.bitbucket,
                    max_items=config.api.max_items,
                    seen=self.seen,
                    events=self.events,
                )
            )
            register_bitbucket_actions(
                self.registry,
                client=self.bitbucket_client,
                store=self.store,
                dev_repo=atlassian.dev_repo,
                opener=opener,
            )
        else:
            self.store.register("bitbucket", disabled_reason="Brak sekcji bitbucket w config.yaml")
        self.calendar: CalendarSource | None = None
        self._add_google()
        self.claude_sessions = ClaudeSessionsSource(
            self.store, self.events, self.db, self.clock, max_items=config.api.max_items
        )
        self.supervisor.add(self.claude_sessions)
        claude = config.section(CLAUDE_SECTION)
        assert claude is not None  # enabled by default
        self.supervisor.add(
            ClaudeUsageSource(
                AnthropicUsageClient(self.new_http_client()),
                claude,
                self.clock,
                stats=CcusageClient(claude.ccusage_command),
            )
        )
        # M4 block: the meet.join action requires the calendar topic, the `work` account (address
        # for authuser, §9) and the browser's `MeetJoin`.
        google = config.section(GOOGLE_SECTION)
        meet = self._service(MEET_JOIN)
        if (
            google is not None
            and google.calendar is not None
            and "work" in google.accounts
            and meet is not None
            and opener is not None
        ):
            register_meet_actions(
                self.registry,
                store=self.store,
                hub=meet,
                opener=opener,
                email=google.accounts["work"].email,
            )

        # Discord: a volatile topic from the session bus monitor; the discord.open action is always
        # registered.
        if discord is not None:
            assert self.platform.notifications is not None  # checked at the start of __init__
            self.supervisor.add(
                DiscordSource(max_items=config.api.max_items, monitor=self.platform.notifications)
            )
        else:
            self.store.register("discord", disabled_reason="Brak sekcji discord w config.yaml")
        register_discord_actions(self.registry, self.launcher, discord)

        # M5 (Thunderbird): hub, source and action, or a `disabled` topic (pattern of Jira and
        # Bitbucket).
        self.mail_hub: MailHub | None = None
        mail = config.section(MAIL_SECTION)
        mail_blocked = self._blocked(MAIL_SECTION.id, URL_OPENER)
        if mail_blocked is not None:
            self.store.register("mail", disabled_reason=mail_blocked)
        elif mail is not None:
            assert opener is not None  # not blocked
            self.mail_hub = MailHub(self.clock)
            self._add_extension(self.mail_hub)
            self.supervisor.add(
                MailSource(
                    self.mail_hub,
                    mail,
                    seen=self.seen,
                    events=self.events,
                    max_items=config.api.max_items,
                )
            )
            register_mail_actions(self.registry, store=self.store, opener=opener, config=mail)
        else:
            self.store.register("mail", disabled_reason="Brak sekcji mail w config.yaml")

        # M7 block: the media topic and the media.* actions (always enabled).
        assert self.platform.media is not None  # checked at the start of __init__
        media = config.section(MEDIA_SECTION)
        assert media is not None  # enabled by default
        self.media = MediaSource(media, self.platform.media)
        self.supervisor.add(self.media)
        register_media_actions(self.registry, self.media)

        # M7: the mic topic (always enabled) and the mic.* actions.
        assert self.platform.microphone is not None  # checked at the start of __init__
        self.mic = MicSource(self.platform.microphone)
        self.supervisor.add(self.mic)
        register_mic_actions(self.registry, self.mic)
        register_session_actions(self.registry, self.session)

        # Computer stats: a volatile `system` topic every 2 s (always enabled, no config).
        assert self.platform.stats is not None  # checked at the start of __init__
        self.supervisor.add(SystemSource(self.platform.stats))

        # M7: the macros topic (engine below, after the actions, because built-in macros depend on
        # the registry).
        self.store.register("macros")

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

        # M7: the macro engine after all actions (built-in macros are created from the registry).
        # Without a terminal on the platform or the browser's `BrowserTabs` the step has no
        # executor ("krok niedostępny").
        self.step_executors: dict[str, StepExecutor] = {
            "action": action_executor(self.registry),
            "wait": wait_executor,
            "launch": launch_executor(self.launcher),
        }
        tabs = self._service(BROWSER_TABS)
        if tabs is not None:
            self.step_executors["browser.tab_group"] = tab_group_executor(tabs)
            self.step_executors["browser.tabs"] = browser_tabs_executor(tabs)
        if self.platform.terminal is not None:
            self.step_executors["terminal"] = terminal_executor(self.platform.terminal)
        macros = config.section(MACROS_SECTION)
        assert macros is not None  # enabled by default
        self.macros = MacroEngine(
            publish=partial(self.store.publish, "macros"),
            events=self.events,
            clock=self.clock,
            initial=partial(self._topic_data, "macros"),
            favorites=macros.board.favorites if macros.board is not None else None,
        )
        for macro in macros.items:
            self.macros.add(
                StepsMacro(
                    macro.id,
                    macro.label,
                    macro.steps,
                    self.step_executors,
                    active=self._session_active,
                    icon=macro.icon,
                    color=macro.color,
                )
            )
        if macros.standup is not None:
            self.macros.add(
                StandupMacro(
                    macros.standup,
                    jira=self.jira_client,
                    site=atlassian.jira.site if atlassian.jira else None,
                    ticket_regex=atlassian.branch.pattern,
                    clock=self.clock,
                )
            )
        for builtin in branch_macros(
            self.registry, self.step_executors, active=self._session_active
        ):
            self.macros.add(builtin)
        register_macro_actions(self.registry, self.macros)

        self.hub = ClientHub(self.store, self.events, self.gate, self.registry, version=__version__)
        # Cover art: one `MediaArt` for the HTTP route and the USB link (shared memory of the last
        # cover).
        self.media_art = MediaArt(self.new_http_client(), self._media_art_url)
        # USB display (ESP display plan, D4): a daemon task alongside the server, not a source.
        self.usb_link: UsbDisplayLink | None = None
        if config.display_usb.enabled:
            assert self.platform.serial is not None  # checked at the start of __init__
            self.usb_link = UsbDisplayLink(
                self.hub, self.media_art, serial=self.platform.serial, clock=self.clock
            )
        self.server = ApiServer(
            self.hub,
            host=config.api.host,
            port=config.api.port,
            token=token,
            extra_routes=[
                *claude_hook_routes(self.claude_sessions.handle_hook),
                *(route for hub in self.extensions.values() for route in hub.routes()),
                *ui_routes(config.ui.dir / "index.html" if config.ui.dir else None),
                *media_art_routes(self.media_art, self.hub.active),
                *self._module_routes,
            ],
        )
        self._started = False

    def _add_modules(self, modules: Sequence[Module[Any, Any]]) -> None:
        """Resolves and builds the modules, then wires what they returned (spec: loader)."""
        self.resolution: Resolution = resolve(modules, self.config, self.platform)
        for disabled in self.resolution.disabled:
            for topic in disabled.module.topics:
                self.store.register(
                    topic.name, disabled_reason=disabled.reason, volatile=topic.volatile
                )
        self.built: tuple[BuiltModule, ...] = build_modules(
            self.resolution, self._module_context, into=self._built_so_far
        )
        # What the remaining hand wiring may need from the modules.
        self.services: Mapping[ServiceKey[Any], object] = {
            key: service for built in self.built for key, service in built.parts.services.items()
        }
        for built in self.built:
            parts = built.parts
            for source in parts.sources:
                self.supervisor.add(source)
            with_source = {source.topic for source in parts.sources}
            for topic in built.module.topics:
                if topic.name in with_source:
                    continue
                self.store.register(
                    topic.name,
                    disabled_reason=parts.disabled_topics.get(topic.name),
                    volatile=topic.volatile,
                )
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
        )

    def _service(self, key: ServiceKey[T]) -> T | None:
        """A service of a built module for the hand wiring; `None` when no built module has it."""
        return self.services.get(key)  # type: ignore[return-value]

    def _blocked(self, section_id: str, key: ServiceKey[Any]) -> str | None:
        """The loader's reason when a hand-wired section is present but its required service is
        missing (a module would be disabled as a whole); otherwise `None`.
        """
        if section_id not in self.config.sections or key in self.services:
            return None
        return missing_service_reason(key, self.resolution)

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

    def _add_google(self) -> None:
        """Google topics (spec §7.7–§7.9): an account once per name, a separate HTTP client per
        topic.

        A missing token file does not stop startup: the account's topics get an `auth` error with a
        hint, and a token saved later by `zerknij auth google` works without a restart.
        """
        config = self.config
        google = config.section(GOOGLE_SECTION)
        accounts: dict[GoogleAccountName, GoogleAccount] = {}

        def account(name: GoogleAccountName) -> GoogleAccount:
            if name not in accounts:
                # The config checks that the account of every topic has an entry in google.accounts.
                assert google is not None
                email = google.accounts[name].email
                accounts[name] = GoogleAccount(name, email, paths.google_token_file(name))
            return accounts[name]

        blocked = self._blocked(GOOGLE_SECTION.id, URL_OPENER)
        if blocked is not None:
            for topic in ("calendar", "chat", "tasks"):
                self.store.register(topic, disabled_reason=blocked)
            return
        opener = self._service(URL_OPENER)
        max_items = config.api.max_items
        calendar = google.calendar if google is not None else None
        chat = google.chat if google is not None else None
        tasks_config = google.tasks if google is not None else None
        if calendar is not None:
            client = CalendarClient(self.new_http_client(), account(calendar.account))
            self.calendar = CalendarSource(
                client, calendar, self.clock, events=self.events, max_items=max_items
            )
            self.supervisor.add(self.calendar)
        else:
            self.store.register("calendar", disabled_reason="Brak sekcji calendar w config.yaml")
        if chat is not None:
            chat_client = ChatClient(self.new_http_client(), account(chat.account))
            self.supervisor.add(
                ChatSource(
                    chat_client,
                    chat,
                    self.clock,
                    seen=self.seen,
                    events=self.events,
                    max_items=max_items,
                )
            )
            assert opener is not None  # not blocked
            register_chat_actions(self.registry, self.store, opener)
        else:
            self.store.register("chat", disabled_reason="Brak sekcji chat w config.yaml")
        if tasks_config is not None:
            tasks_client = TasksClient(self.new_http_client(), account(tasks_config.account))
            tasks = TasksSource(
                tasks_client,
                tasks_config,
                self.clock,
                publish=partial(self.store.publish, "tasks"),
                max_items=max_items,
                initial=partial(self._topic_data, "tasks"),
            )
            self.supervisor.add(tasks)
            register_tasks_actions(self.registry, tasks, self.supervisor)
        else:
            self.store.register("tasks", disabled_reason="Brak sekcji tasks w config.yaml")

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

    def _session_active(self) -> bool:
        """Session state before every macro step (spec §10.1, decision 2)."""
        return is_active(self.store.get("session"))

    def _topic_data(self, topic: str) -> dict[str, Any] | None:
        """Current `data` of the topic in the store (after startup also restored from the
        database).
        """
        state = self.store.get(topic)
        return None if state is None else state.data

    def _media_art_url(self) -> str | None:
        """Cover-art address from the `media` topic (`MediaData.art_url`)."""
        data = self._topic_data("media")
        value = None if data is None else data.get("art_url")
        return value if isinstance(value, str) else None

    def new_http_client(self) -> httpx.AsyncClient:
        """Own HTTP client for one integration (spec §11); `_release` closes all of them."""
        client = self._http_factory()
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
        self.macros.start()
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
        self.session.mark_logging_out()
        # Hubs close in parallel with the server (extensions get 1001): the §11 budget is unchanged.
        # `eager_start`: the server's `close_all` starts synchronously as before (clients get the
        # last snapshot and 4001 before the forwarders send anything else).
        loop = asyncio.get_running_loop()
        server_stop = asyncio.Task(self.server.stop(), loop=loop, eager_start=True)
        # Macros also in parallel (≤ CLOSE_TIMEOUT_S), before the sources: the §11 budget is
        # unchanged. The USB link in parallel (≤ server.STOP_MAX_S): the board gets a snapshot
        # without content and `end(4001)` from `close_all` or from the link itself when `close_all`
        # is waiting for the board. Module `on_stop` hooks run like the macros, in parallel and
        # before the sources.
        hooks = [(built.module.id, hook) for built in self.built for hook in built.parts.on_stop]
        hubs = list(self.extensions.values())
        results = await asyncio.gather(
            server_stop,
            self.macros.close(),
            self._close_usb_link(),
            *(hub.close() for hub in hubs),
            *(_await_hook(hook) for _, hook in hooks),
            return_exceptions=True,
        )
        server_result, macros_result, usb_result, *rest = results
        hub_results, hook_results = rest[: len(hubs)], rest[len(hubs) :]
        if isinstance(usb_result, Exception):
            log.warning("usb_display_close_failed", error=type(usb_result).__name__)
        if isinstance(macros_result, Exception):
            log.warning("macros_close_failed", error=type(macros_result).__name__)
        for result in hub_results:
            if isinstance(result, Exception):
                log.warning("extension_close_failed", error=type(result).__name__)
        for (module_id, _), result in zip(hooks, hook_results, strict=True):
            if isinstance(result, Exception):
                log.warning("module_stop_failed", module=module_id, error=type(result).__name__)
        if isinstance(server_result, BaseException):
            raise server_result  # as before: a server error interrupts the stop
        await self.supervisor.stop()
        if self.calendar is not None:
            self.calendar.close()
        await self._close_modules()
        await self._release()
        log.info("daemon_stopped")

    async def _close_modules(self) -> None:
        await _close_built(self.built)

    async def _close_usb_link(self) -> None:
        if self.usb_link is not None:
            await self.usb_link.close()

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


async def run_daemon(config: Config, *, token: str, secrets: Secrets, db_path: Path) -> None:
    """Runs until SIGTERM or SIGINT. When it cannot start, it raises StartupError."""
    daemon = Daemon(config, token=token, db_path=db_path, secrets=secrets)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await daemon.start()
    await stop.wait()
    try:
        await asyncio.wait_for(daemon.stop(), timeout=SHUTDOWN_TIMEOUT_S)
    except TimeoutError:
        log.error("shutdown_timeout", timeout_s=SHUTDOWN_TIMEOUT_S)
