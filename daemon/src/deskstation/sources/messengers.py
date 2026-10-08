"""Temat `messengers` (spec §7.10): liczniki z tytułów kart Messengera i WhatsAppa.

Karty przychodzą z `BrowserHub` (tylko pasujące do `browser.watch`). Tytuł karty służy
wyłącznie do odczytu liczby: nie trafia do tematu, zdarzeń, logów ani komunikatów błędów
(spec §12). `new_item` ma stałą etykietę komunikatora (decyzja 3).
"""

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from deskstation.config import BrowserConfig, BrowserWatch, MessengerApp
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.core.topics import ErrorKind
from deskstation.hubs.browser import BrowserHub, ExtTab
from deskstation.hubs.watch import watched_apps

TOPIC = "messengers"
APPS: tuple[MessengerApp, ...] = ("messenger", "whatsapp")
APP_LABELS: dict[MessengerApp, str] = {"messenger": "Messenger", "whatsapp": "WhatsApp"}
SETTLE_S = 30.0
DISPLAY_SETTLE_S = 5.0
NOT_CONNECTED = "Chrome niepołączony"

_DIGITS = re.compile(r"[0-9]{1,5}")


class AppState(BaseModel):
    unread: int
    open: bool


class MessengersData(BaseModel):
    messenger: AppState
    whatsapp: AppState


def unread_from_title(title: str, pattern: re.Pattern[str]) -> int | None:
    """Liczba z grupy 1 wzorca (1–5 cyfr ASCII); `None`, gdy jej nie ma."""
    match = pattern.search(title)
    if match is None or match.re.groups < 1:
        return None
    group = match.group(1)
    if group is None or _DIGITS.fullmatch(group) is None:
        return None
    return int(group)


def build_messengers(
    tabs: Sequence[ExtTab], watch: BrowserWatch, pattern: re.Pattern[str]
) -> MessengersData:
    """Maksimum liczby z tytułów pasujących kart na komunikator; `open`, gdy jest karta."""
    watch_dump = watch.model_dump()
    unread: dict[MessengerApp, int] = dict.fromkeys(APPS, 0)
    opened: dict[MessengerApp, bool] = dict.fromkeys(APPS, False)
    for tab in tabs:
        apps = watched_apps(tab.url, watch_dump)
        if not apps:
            continue
        number = unread_from_title(tab.title, pattern)
        for app in APPS:
            if app not in apps:
                continue
            opened[app] = True
            if number is not None and number > unread[app]:
                unread[app] = number
    return MessengersData(
        messenger=AppState(unread=unread["messenger"], open=opened["messenger"]),
        whatsapp=AppState(unread=unread["whatsapp"], open=opened["whatsapp"]),
    )


def initial_reference(data: Mapping[str, Any] | None, app: MessengerApp) -> int | None:
    """Ostatni opublikowany licznik otwartej karty (po restarcie z SQLite); inaczej `None`."""
    if not isinstance(data, Mapping):
        return None
    state = data.get(app)
    if not isinstance(state, Mapping) or state.get("open") is not True:
        return None
    unread = state.get("unread")
    if isinstance(unread, int) and not isinstance(unread, bool) and unread >= 0:
        return unread
    return None


class UnreadTracker:
    """Reguła `new_item` dla jednego komunikatora (decyzja 3, wstrzymanie z decyzji 23).

    Wzrost ponad punkt odniesienia to zdarzenie od razu; spadek obniża punkt odniesienia
    dopiero, gdy trwa łącznie `settle_s` przy otwartej karcie (ładowanie i miganie tytułu go
    nie ruszają). Brak karty i rozłączenie wstrzymują odliczanie spadku i nie zmieniają punktu
    odniesienia. Pierwsza obserwacja w ogóle tylko go ustawia, z rozgrzewką `settle_s`.
    """

    def __init__(self, initial: int | None, *, settle_s: float = SETTLE_S) -> None:
        self._reference = initial
        self._settle_s = settle_s
        self._warmup_until: float | None = None
        self._dropping = False
        self._drop_elapsed = 0.0  # czas spadku przy otwartej karcie przed ostatnim wstrzymaniem
        self._drop_resumed: float | None = None  # `None`: spadek wstrzymany albo go nie ma
        self._last: int | None = None
        self._last_seen: float | None = None

    @property
    def reference(self) -> int | None:
        return self._reference

    def pause(self, now: float | None = None) -> None:
        """Wstrzymuje odliczanie spadku; bez `now` liczy do ostatniej obserwacji."""
        until = now if now is not None else self._last_seen
        if self._drop_resumed is not None and until is not None:
            self._drop_elapsed += max(0.0, until - self._drop_resumed)
        self._drop_resumed = None

    def _end_drop(self) -> None:
        self._dropping = False
        self._drop_elapsed = 0.0
        self._drop_resumed = None

    def observe(self, unread: int, *, open: bool, now: float) -> bool:
        if not open:
            self.pause(now)
            return False
        self._last_seen = now
        if self._reference is None:
            self._reference = unread
            self._warmup_until = now + self._settle_s
            self._last = unread
            return False
        if self._warmup_until is not None:
            if now < self._warmup_until:
                # Maksimum z rozgrzewki (decyzja 24): migający tytuł nie zaniży punktu odniesienia.
                self._reference = max(self._reference, unread)
                self._last = unread
                return False
            self._warmup_until = None
        if self._dropping:
            if self._drop_resumed is None:
                self._drop_resumed = now  # wznowienie po zamknięciu karty albo rozłączeniu
            elapsed = self._drop_elapsed + (now - self._drop_resumed)
            if self._last is not None and elapsed >= self._settle_s:
                self._reference = self._last
                self._end_drop()
        event = False
        if unread > self._reference:
            event = True
            self._reference = unread
            self._end_drop()
        elif unread == self._reference:
            self._end_drop()
        elif not self._dropping:
            self._dropping = True
            self._drop_elapsed = 0.0
            self._drop_resumed = now
        self._last = unread
        return event


class DisplayUnread:
    """Publikowany `unread` jednego komunikatora (decyzja 22): wzrost od razu, spadek po
    `settle_s` bez liczby równej albo wyższej od wyświetlanej. Zamknięta karta daje 0 od razu.
    """

    def __init__(self, initial: int | None, *, settle_s: float = DISPLAY_SETTLE_S) -> None:
        self._shown = initial
        self._settle_s = settle_s
        self._low_since: float | None = None

    @property
    def deadline(self) -> float | None:
        """Chwila (zegar monotoniczny), w której trwający spadek zostanie wyświetlony."""
        return None if self._low_since is None else self._low_since + self._settle_s

    def pause(self) -> None:
        self._low_since = None

    def update(self, unread: int, *, open: bool, now: float) -> int:
        if not open:
            self._shown = None
            self._low_since = None
            return 0
        if self._shown is None or unread >= self._shown:
            self._shown = unread
            self._low_since = None
        elif self._low_since is None:
            self._low_since = now
        elif now - self._low_since >= self._settle_s:
            self._shown = unread
            self._low_since = None
        return self._shown


class MessengersSource(EventSource):
    topic = TOPIC

    def __init__(
        self,
        hub: BrowserHub,
        browser: BrowserConfig,
        *,
        initial: Callable[[], dict[str, Any] | None],
        settle_s: float | None = None,
        display_settle_s: float | None = None,
    ) -> None:
        self._hub = hub
        self._browser = browser
        self._initial = initial
        self._settle_s = settle_s
        self._display_settle_s = display_settle_s

    async def run(self, ctx: SourceContext) -> None:
        settle_s = SETTLE_S if self._settle_s is None else self._settle_s
        display_s = DISPLAY_SETTLE_S if self._display_settle_s is None else self._display_settle_s
        data = self._initial()
        trackers = {
            app: UnreadTracker(initial_reference(data, app), settle_s=settle_s) for app in APPS
        }
        displays = {
            app: DisplayUnread(initial_reference(data, app), settle_s=display_s) for app in APPS
        }
        published: MessengersData | None = None
        subscription = self._hub.subscribe()
        try:
            while True:
                deadlines = [d.deadline for d in displays.values() if d.deadline is not None]
                timeout = max(0.0, min(deadlines) - ctx.clock.monotonic()) if deadlines else None
                woken = True
                try:
                    async with asyncio.timeout(timeout):
                        await subscription.wait()
                except TimeoutError:
                    woken = False  # termin spadku: tylko wyświetlana liczba, bez `observe`
                now = ctx.clock.monotonic()
                if not self._hub.connected:
                    for app in APPS:
                        trackers[app].pause(now)
                        displays[app].pause()
                    ctx.fail(ErrorKind.UNAVAILABLE, NOT_CONNECTED)
                    published = None
                    continue
                tabs = self._hub.tabs
                if tabs is None:
                    # Połączenie bez ramki `tabs` (hub zeruje karty przy połączeniu i rozłączeniu):
                    # rozłączenie mogło zlać się z tym powiadomieniem, więc też pauza.
                    for app in APPS:
                        trackers[app].pause(now)
                        displays[app].pause()
                    continue
                raw = build_messengers(tabs, self._browser.watch, self._browser.unread_pattern)
                shown = {}
                for app in APPS:
                    state: AppState = getattr(raw, app)
                    shown[app] = AppState(
                        unread=displays[app].update(state.unread, open=state.open, now=now),
                        open=state.open,
                    )
                current = MessengersData(**shown)
                if current != published:
                    ctx.publish(current)
                    published = current
                if not woken:
                    continue
                for app in APPS:
                    state = getattr(raw, app)
                    if trackers[app].observe(state.unread, open=state.open, now=now):
                        ctx.emit("new_item", {"topic": TOPIC, "id": app, "title": APP_LABELS[app]})
        finally:
            subscription.close()
