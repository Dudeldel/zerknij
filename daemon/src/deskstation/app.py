"""Złożenie daemona i jego cykl życia (spec §4, §11)."""

import asyncio
import signal
import sqlite3
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import structlog

from deskstation import __version__, paths
from deskstation.actions.bitbucket import register_bitbucket_actions
from deskstation.actions.chat import register_chat_actions
from deskstation.actions.discord import register_discord_actions
from deskstation.actions.jira import register_jira_actions
from deskstation.actions.macros import register_macro_actions
from deskstation.actions.mail import register_mail_actions
from deskstation.actions.media import register_media_actions
from deskstation.actions.meet import register_meet_actions
from deskstation.actions.messengers import register_messengers_actions
from deskstation.actions.mic import register_mic_actions
from deskstation.actions.refresh import register_refresh
from deskstation.actions.session import register_session_actions
from deskstation.actions.tasks import register_tasks_actions
from deskstation.api.clients import ClientHub
from deskstation.api.hooks import claude_hook_routes
from deskstation.api.media_art import MediaArt, media_art_routes
from deskstation.api.server import ApiServer
from deskstation.api.ui import ui_routes
from deskstation.config import Config, GoogleAccountName
from deskstation.core.actions import ActionRegistry
from deskstation.core.clock import Clock, SystemClock
from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.privacy import PrivacyGate, is_active
from deskstation.core.seen import SeenStore
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.hubs.base import ExtensionHub
from deskstation.hubs.browser import BrowserHub, ExtensionUrlOpener
from deskstation.hubs.mail import MailHub
from deskstation.integrations.anthropic_usage import AnthropicUsageClient
from deskstation.integrations.bitbucket import BitbucketClient
from deskstation.integrations.ccusage import CcusageClient
from deskstation.integrations.chrome import ChromeOpener, UrlOpener
from deskstation.integrations.google_account import GoogleAccount
from deskstation.integrations.google_calendar import CalendarClient
from deskstation.integrations.google_chat import ChatClient
from deskstation.integrations.google_tasks import TasksClient
from deskstation.integrations.http_client import make_http_client
from deskstation.integrations.jira import JiraClient
from deskstation.integrations.launcher import Launcher
from deskstation.integrations.openmeteo import OpenMeteoClient
from deskstation.macros.engine import MacroEngine
from deskstation.macros.standup import StandupMacro
from deskstation.macros.steps import (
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
from deskstation.secrets import Secrets
from deskstation.sources.bitbucket import BitbucketSource
from deskstation.sources.calendar import CalendarSource
from deskstation.sources.chat import ChatSource
from deskstation.sources.claude_sessions import ClaudeSessionsSource
from deskstation.sources.claude_usage import ClaudeUsageSource
from deskstation.sources.clock import ClockSource
from deskstation.sources.discord import DiscordSource
from deskstation.sources.health import (
    DaemonHealth,
    DisplayUsbHealth,
    ExtensionHealth,
    HealthSource,
    display_usb_disabled,
)
from deskstation.sources.jira import JiraSource
from deskstation.sources.mail import MailSource
from deskstation.sources.media import MediaSource
from deskstation.sources.messengers import MessengersSource
from deskstation.sources.mic import MicSource
from deskstation.sources.session import SessionSource
from deskstation.sources.system import SystemSource
from deskstation.sources.tasks import TasksSource
from deskstation.sources.weather import WeatherSource
from deskstation.usblink.link import UsbDisplayLink

log = structlog.get_logger(__name__)

SHUTDOWN_TIMEOUT_S = 5.0


class StartupError(Exception):
    """Daemon nie może wystartować (np. zajęty port); komunikat czytelny dla człowieka."""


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
        session_bus_address: str | None = None,
    ) -> None:
        self.config = config
        self.secrets = secrets or Secrets()
        # Spójność sekretów z configiem przed otwarciem bazy i utworzeniem klientów HTTP:
        # StartupError nie zostawia po sobie niczego do sprzątania.
        jira_credentials = self.secrets.jira
        bitbucket_credentials = self.secrets.bitbucket
        if config.jira is not None and jira_credentials is None:
            raise StartupError("Brak sekcji jira w secrets.yaml")
        if config.bitbucket is not None and bitbucket_credentials is None:
            raise StartupError("Brak sekcji bitbucket w secrets.yaml")
        # Huby rozszerzeń (spec §4.1): przed otwarciem bazy, więc powtórzona nazwa nie zostawia
        # nic do sprzątania. Bloki M4 i M5 dopisują swoje huby (`self.extensions[hub.name] = hub`)
        # przed utworzeniem `ApiServer`; opener i akcje powstają dopiero niżej.
        self.extensions: dict[str, ExtensionHub] = {}
        for hub in extension_hubs:
            if hub.name in self.extensions:
                raise ValueError(f"Powtórzona nazwa huba rozszerzenia: {hub.name}")
            self.extensions[hub.name] = hub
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
        self.gate = PrivacyGate(show_counts=config.privacy.show_counts)
        self._http_factory = http_factory
        self._http_clients: list[httpx.AsyncClient] = []
        self.launcher = Launcher()
        # Blok M4: hub Chrome i opener z rozszerzeniem. Nazwa `ChromeOpener` z modułu `app`
        # zostaje fallbackiem (podmiana w testach dalej działa).
        fallback = ChromeOpener(self.launcher, config.browser.chrome_command)
        # `launch_browser`: Chrome startuje z pierwszym adresem grupy jak przy otwieraniu (M7).
        self.browser_hub = BrowserHub(
            clock=self.clock,
            browser=config.browser,
            events=self.events,
            launch_browser=fallback.open,
        )
        self.extensions[self.browser_hub.name] = self.browser_hub
        self.opener: UrlOpener = ExtensionUrlOpener(self.browser_hub, fallback)
        self.session = session_source or SessionSource(self.clock)

        self.supervisor.add(self.session)
        self.supervisor.add(ClockSource(self.clock))
        if config.weather is not None:
            client = OpenMeteoClient(self.new_http_client())
            self.supervisor.add(WeatherSource(client, config.weather, self.clock))
        else:
            self.store.register("weather", disabled_reason="Brak sekcji weather w config.yaml")
        self.jira_client: JiraClient | None = None
        if config.jira is not None:
            assert jira_credentials is not None  # sprawdzone na początku __init__
            self.jira_client = JiraClient(
                self.new_http_client(), api_url=config.jira.api_url, credentials=jira_credentials
            )
            self.supervisor.add(
                JiraSource(
                    self.jira_client,
                    config.jira,
                    max_items=config.api.max_items,
                    seen=self.seen,
                    events=self.events,
                )
            )
            register_jira_actions(
                self.registry,
                client=self.jira_client,
                config=config.jira,
                branch=config.branch,
                dev_repo=config.dev_repo,
                opener=self.opener,
                supervisor=self.supervisor,
            )
        else:
            self.store.register("jira", disabled_reason="Brak sekcji jira w config.yaml")
        self.bitbucket_client: BitbucketClient | None = None
        if config.bitbucket is not None:
            assert bitbucket_credentials is not None  # sprawdzone na początku __init__
            self.bitbucket_client = BitbucketClient(
                self.new_http_client(), credentials=bitbucket_credentials
            )
            self.supervisor.add(
                BitbucketSource(
                    self.bitbucket_client,
                    config.bitbucket,
                    max_items=config.api.max_items,
                    seen=self.seen,
                    events=self.events,
                )
            )
            register_bitbucket_actions(
                self.registry,
                client=self.bitbucket_client,
                store=self.store,
                dev_repo=config.dev_repo,
                opener=self.opener,
            )
        else:
            self.store.register("bitbucket", disabled_reason="Brak sekcji bitbucket w config.yaml")
        self.calendar: CalendarSource | None = None
        self._add_google()
        self.claude_sessions = ClaudeSessionsSource(
            self.store, self.events, self.db, self.clock, max_items=config.api.max_items
        )
        self.supervisor.add(self.claude_sessions)
        self.supervisor.add(
            ClaudeUsageSource(
                AnthropicUsageClient(self.new_http_client()),
                config.claude,
                self.clock,
                stats=CcusageClient(config.claude.ccusage_command),
            )
        )
        # Blok M4: akcja meet.join wymaga tematu calendar i konta `work` (adres do authuser, §9).
        if (
            config.calendar is not None
            and config.google is not None
            and "work" in config.google.accounts
        ):
            register_meet_actions(
                self.registry,
                store=self.store,
                hub=self.browser_hub,
                opener=self.opener,
                email=config.google.accounts["work"].email,
            )

        # Blok M4: temat messengers z kart Chrome i akcja messengers.open (zawsze włączone).
        self.supervisor.add(
            MessengersSource(
                self.browser_hub, config.browser, initial=partial(self._topic_data, "messengers")
            )
        )
        register_messengers_actions(self.registry, self.opener)

        # Discord: temat ulotny z monitora szyny sesji; akcja discord.open zawsze zarejestrowana.
        if config.discord is not None:
            self.supervisor.add(
                DiscordSource(max_items=config.api.max_items, bus_address=session_bus_address)
            )
        else:
            self.store.register("discord", disabled_reason="Brak sekcji discord w config.yaml")
        register_discord_actions(self.registry, self.launcher, config.discord)

        # M5 (Thunderbird): hub, źródło i akcja albo temat `disabled` (wzór Jira i Bitbucket).
        self.mail_hub: MailHub | None = None
        if config.mail is not None:
            self.mail_hub = MailHub(self.clock)
            self.extensions[self.mail_hub.name] = self.mail_hub
            self.supervisor.add(
                MailSource(
                    self.mail_hub,
                    config.mail,
                    seen=self.seen,
                    events=self.events,
                    max_items=config.api.max_items,
                )
            )
            register_mail_actions(
                self.registry, store=self.store, opener=self.opener, config=config.mail
            )
        else:
            self.store.register("mail", disabled_reason="Brak sekcji mail w config.yaml")

        # Blok M7: temat media (MPRIS) i akcje media.* (zawsze włączone).
        self.media = MediaSource(config.media, bus_address=session_bus_address)
        self.supervisor.add(self.media)
        register_media_actions(self.registry, self.media)

        # M7: temat mic z pactl (zawsze włączony) i akcje mic.*.
        self.mic = MicSource()
        self.supervisor.add(self.mic)
        register_mic_actions(self.registry, self.mic)
        register_session_actions(self.registry, self.session)

        # Statystyki komputera: temat ulotny `system` co 2 s (zawsze włączony, bez configu).
        self.supervisor.add(SystemSource())

        # M7: temat makr (silnik niżej, po akcjach, bo makra wbudowane zależą od rejestru).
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

        # M7: silnik makr po wszystkich akcjach (makra wbudowane powstają z rejestru). Zadanie 6
        # dopisuje wykonawcę kroku `terminal` do `step_executors`.
        self.step_executors: dict[str, StepExecutor] = {
            "action": action_executor(self.registry),
            "wait": wait_executor,
            "launch": launch_executor(self.launcher),
            "browser.tab_group": tab_group_executor(self.browser_hub),
            "browser.tabs": browser_tabs_executor(self.browser_hub),
        }
        self.step_executors["terminal"] = terminal_executor(self.launcher)
        self.macros = MacroEngine(
            publish=partial(self.store.publish, "macros"),
            events=self.events,
            clock=self.clock,
            initial=partial(self._topic_data, "macros"),
            favorites=config.macro_board.favorites if config.macro_board is not None else None,
        )
        for macro in config.macros:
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
        if config.standup is not None:
            self.macros.add(
                StandupMacro(
                    config.standup,
                    jira=self.jira_client,
                    site=config.jira.site if config.jira else None,
                    ticket_regex=config.branch.pattern,
                    clock=self.clock,
                )
            )
        for builtin in branch_macros(
            self.registry, self.step_executors, active=self._session_active
        ):
            self.macros.add(builtin)
        register_macro_actions(self.registry, self.macros)

        self.hub = ClientHub(self.store, self.events, self.gate, self.registry, version=__version__)
        # Okładka: jedna `MediaArt` dla trasy HTTP i łącza USB (wspólna pamięć ostatniej okładki).
        self.media_art = MediaArt(self.new_http_client(), self._media_art_url)
        # Ekran USB (plan ekranu ESP, D4): zadanie daemona obok serwera, nie źródło.
        self.usb_link: UsbDisplayLink | None = (
            UsbDisplayLink(self.hub, self.media_art, clock=self.clock)
            if config.display_usb.enabled
            else None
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
            ],
        )
        self._started = False

    def _add_google(self) -> None:
        """Tematy Google (spec §7.7–§7.9): konto raz na nazwę, własny klient HTTP na temat.

        Brak pliku tokenu nie zatrzymuje startu: tematy konta dostają błąd `auth` z podpowiedzią,
        a token zapisany później przez `deskstation auth google` działa bez restartu.
        """
        config = self.config
        accounts: dict[GoogleAccountName, GoogleAccount] = {}

        def account(name: GoogleAccountName) -> GoogleAccount:
            if name not in accounts:
                # Config sprawdza, że konto każdego tematu ma wpis w google.accounts.
                assert config.google is not None
                email = config.google.accounts[name].email
                accounts[name] = GoogleAccount(name, email, paths.google_token_file(name))
            return accounts[name]

        max_items = config.api.max_items
        if config.calendar is not None:
            client = CalendarClient(self.new_http_client(), account(config.calendar.account))
            self.calendar = CalendarSource(
                client, config.calendar, self.clock, events=self.events, max_items=max_items
            )
            self.supervisor.add(self.calendar)
        else:
            self.store.register("calendar", disabled_reason="Brak sekcji calendar w config.yaml")
        if config.chat is not None:
            chat_client = ChatClient(self.new_http_client(), account(config.chat.account))
            self.supervisor.add(
                ChatSource(
                    chat_client,
                    config.chat,
                    self.clock,
                    seen=self.seen,
                    events=self.events,
                    max_items=max_items,
                )
            )
            register_chat_actions(self.registry, self.store, self.opener)
        else:
            self.store.register("chat", disabled_reason="Brak sekcji chat w config.yaml")
        if config.tasks is not None:
            tasks_client = TasksClient(self.new_http_client(), account(config.tasks.account))
            tasks = TasksSource(
                tasks_client,
                config.tasks,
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
        """Stan hubów w chwili budowy tematu `health` (kolejność dopisywania hubów nieważna)."""
        return {name: hub.health() for name, hub in self.extensions.items()}

    def _display_usb_health(self) -> DisplayUsbHealth:
        """Stan ekranu USB w chwili budowy tematu `health` (`disabled` bez łącza)."""
        return display_usb_disabled() if self.usb_link is None else self.usb_link.health()

    def _session_active(self) -> bool:
        """Stan sesji przed każdym krokiem makra (spec §10.1, decyzja 2)."""
        return is_active(self.store.get("session"))

    def _topic_data(self, topic: str) -> dict[str, Any] | None:
        """Bieżące `data` tematu w store (po starcie także przywrócone z bazy)."""
        state = self.store.get(topic)
        return None if state is None else state.data

    def _media_art_url(self) -> str | None:
        """Adres okładki z tematu `media` (`MediaData.art_url`)."""
        data = self._topic_data("media")
        value = None if data is None else data.get("art_url")
        return value if isinstance(value, str) else None

    def new_http_client(self) -> httpx.AsyncClient:
        """Własny klient HTTP dla jednej integracji (spec §11); `_release` zamyka wszystkie."""
        client = self._http_factory()
        self._http_clients.append(client)
        return client

    async def start(self) -> None:
        """Przywrócenie stanu, API, źródła (spec §11). Błąd API to StartupError po sprzątnięciu.

        Tylko raz: sprzątanie po nieudanym drugim starcie zamknęłoby działający daemon.
        """
        if self._started:
            raise RuntimeError("Daemon.start() można wywołać tylko raz")
        self._started = True
        self.store.restore()
        self.macros.start()
        try:
            await self.server.start()
        except OSError as exc:
            await self._release()
            listen = self.config.api.listen
            raise StartupError(
                f"Nie można uruchomić API na {listen}: {exc.strerror or exc}"
            ) from exc
        self.supervisor.start()
        if self.usb_link is not None:
            self.usb_link.start()  # po starcie API (plan ekranu ESP, D4)
        log.info(
            "daemon_started",
            version=__version__,
            host=self.config.api.host,
            port=self.server.bound_port,
        )

    async def stop(self) -> None:
        self.session.mark_logging_out()
        # Huby zamykają się równolegle z serwerem (rozszerzenia dostają 1001): budżet §11 bez zmian.
        # `eager_start`: `close_all` serwera rusza synchronicznie jak dotąd (klienci dostają
        # ostatni snapshot i 4001, zanim forwardery wyślą cokolwiek innego).
        loop = asyncio.get_running_loop()
        server_stop = asyncio.Task(self.server.stop(), loop=loop, eager_start=True)
        # Makra też równolegle (≤ CLOSE_TIMEOUT_S), przed źródłami: budżet §11 bez zmian.
        # Łącze USB równolegle (≤ server.STOP_MAX_S): płytka dostaje snapshot bez treści i
        # `end(4001)` od `close_all` albo od samego łącza, gdy `close_all` czeka na płytkę.
        results = await asyncio.gather(
            server_stop,
            self.macros.close(),
            self._close_usb_link(),
            *(hub.close() for hub in self.extensions.values()),
            return_exceptions=True,
        )
        server_result, macros_result, usb_result, *hub_results = results
        if isinstance(usb_result, Exception):
            log.warning("usb_display_close_failed", error=type(usb_result).__name__)
        if isinstance(macros_result, Exception):
            log.warning("macros_close_failed", error=type(macros_result).__name__)
        for result in hub_results:
            if isinstance(result, Exception):
                log.warning("extension_close_failed", error=type(result).__name__)
        if isinstance(server_result, BaseException):
            raise server_result  # jak dotąd: błąd serwera przerywa zatrzymanie
        await self.supervisor.stop()
        if self.calendar is not None:
            self.calendar.close()
        await self._release()
        log.info("daemon_stopped")

    async def _close_usb_link(self) -> None:
        if self.usb_link is not None:
            await self.usb_link.close()

    async def _release(self) -> None:
        """Zamyka klientów HTTP integracji i SQLite; błąd jednego klienta nie wstrzymuje reszty."""
        for client in self._http_clients:
            try:
                await client.aclose()
            except Exception:
                log.warning("http_client_close_failed", exc_info=True)
        self.db.close()


async def run_daemon(config: Config, *, token: str, secrets: Secrets, db_path: Path) -> None:
    """Działa do SIGTERM albo SIGINT. Gdy nie może wystartować, rzuca StartupError."""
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
