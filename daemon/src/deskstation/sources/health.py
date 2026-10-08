"""Temat `health` (spec §7.15): stan źródeł, rozszerzeń, ekranu USB i wykrywania blokady."""

import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from deskstation.core.store import StateStore, Subscription
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.core.topics import TopicError, TopicStatus

DEBOUNCE_S = 1.0
PERIOD_S = 30.0


class SourceHealth(BaseModel):
    status: TopicStatus
    last_ok_at: datetime | None
    error: TopicError | None


class DaemonHealth(BaseModel):
    version: str
    started_at: datetime


class ExtensionHealth(BaseModel):
    connected: bool
    version: str | None = None
    since: datetime | None = None


class DisplayUsbHealth(BaseModel):
    """Płytka ekranu przez USB (plan ekranu ESP, D4): bez treści, tylko stan łącza."""

    state: Literal["disabled", "searching", "connected"]
    port: str | None = None
    firmware: str | None = None
    since: datetime | None = None
    problem: Literal["permission", "version"] | None = None


def display_usb_disabled() -> DisplayUsbHealth:
    return DisplayUsbHealth(state="disabled")


class HealthData(BaseModel):
    daemon: DaemonHealth
    session_detection: dict[str, str]
    extensions: dict[str, ExtensionHealth]
    display_usb: DisplayUsbHealth
    sources: dict[str, SourceHealth]


def build_health(
    store: StateStore,
    detection: Callable[[], dict[str, str]],
    daemon: DaemonHealth,
    extensions: Callable[[], dict[str, ExtensionHealth]] = dict,
    display_usb: Callable[[], DisplayUsbHealth] = display_usb_disabled,
) -> HealthData:
    sources: dict[str, SourceHealth] = {}
    for name, state in store.snapshot().items():
        if name == "health":
            continue
        has_data = state.status in (TopicStatus.OK, TopicStatus.STALE)
        # `error` przechodzi wprost (spec §5.4), także dla tematów, które bramka ukrywa przy
        # blokadzie: `health` jest wtedy widoczny, więc komunikat musi spełniać kontrakt
        # `SourceFailure` (bez treści i sekretów).
        sources[name] = SourceHealth(
            status=state.status,
            last_ok_at=state.updated_at if has_data else None,
            error=state.error,
        )
    return HealthData(
        daemon=daemon,
        session_detection=detection(),
        extensions=extensions(),
        display_usb=display_usb(),
        sources=sources,
    )


class HealthSource(EventSource):
    topic = "health"

    def __init__(
        self,
        store: StateStore,
        detection: Callable[[], dict[str, str]],
        daemon: DaemonHealth,
        *,
        extensions: Callable[[], dict[str, ExtensionHealth]] = dict,
        display_usb: Callable[[], DisplayUsbHealth] = display_usb_disabled,
        debounce_s: float = DEBOUNCE_S,
        period_s: float = PERIOD_S,
    ) -> None:
        self._store = store
        self._detection = detection
        self._daemon = daemon
        self._extensions = extensions
        self._display_usb = display_usb
        self._debounce_s = debounce_s
        self._period_s = period_s
        # Temat ulotny -> (status, error) z ostatniej przebudowy albo ostatniej widzianej zmiany.
        self._volatile_seen: dict[str, tuple[TopicStatus, TopicError | None]] = {}

    def _remember_volatile(self) -> None:
        self._volatile_seen = {
            name: (state.status, state.error)
            for name, state in self._store.snapshot().items()
            if self._store.is_volatile(name)
        }

    async def run(self, ctx: SourceContext) -> None:
        subscription = self._store.subscribe()
        try:
            while True:
                health = build_health(
                    self._store,
                    self._detection,
                    self._daemon,
                    self._extensions,
                    self._display_usb,
                )
                self._remember_volatile()
                ctx.publish(health)
                await self._wait_for_change(
                    subscription, (health.session_detection, health.extensions, health.display_usb)
                )
        finally:
            subscription.close()

    async def _wait_for_change(
        self,
        subscription: Subscription,
        observed: tuple[dict[str, str], dict[str, ExtensionHealth], DisplayUsbHealth],
    ) -> None:
        """Wraca po zmianie innego tematu, po zmianie wykrywania blokady, stanu rozszerzeń albo
        ekranu USB albo po `period_s`.

        Zmiany tematów z `debounce_s` od pierwszej trafiają do jednej przebudowy. Wykrywanie
        blokady (odczyt z `SessionSource`), stan rozszerzeń (hubów) i ekranu USB (łącza) to nie
        tematy, więc sprawdzamy je co `debounce_s`. Zmiana tematu ulotnego (np. `system` co 2 s)
        liczy się tylko wtedy, gdy zmienia parę (`status`, `error`): inaczej `health` szedłby do
        klientów co odczyt, także przy blokadzie.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._period_s
        while (remaining := deadline - loop.time()) > 0:
            try:
                await asyncio.wait_for(
                    self._relevant_change(subscription), min(remaining, self._debounce_s)
                )
            except TimeoutError:
                if (self._detection(), self._extensions(), self._display_usb()) != observed:
                    return
                continue
            await _drain(subscription, self._debounce_s)
            return

    async def _relevant_change(self, subscription: Subscription) -> None:
        """Wraca po zmianie tematu zwykłego albo pary (`status`, `error`) tematu ulotnego."""
        while True:
            batch = await subscription.next_batch()
            relevant = False
            for name, state in batch.items():
                if name == "health":
                    continue
                if not self._store.is_volatile(name):
                    relevant = True
                    continue
                pair = (state.status, state.error)
                if self._volatile_seen.get(name) != pair:
                    self._volatile_seen[name] = pair
                    relevant = True
            if relevant:
                return


async def _drain(subscription: Subscription, seconds: float) -> None:
    """Odbiera zmiany przez `seconds`: wszystkie trafią do jednej przebudowy, bez dodatkowej."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while (remaining := deadline - loop.time()) > 0:
        try:
            await asyncio.wait_for(subscription.next_batch(), remaining)
        except TimeoutError:
            return
