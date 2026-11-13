"""`health` topic (spec §7.15): state of sources, extensions, the USB display and lock detection."""

import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from zerknij.core.store import StateStore, Subscription
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import TopicError, TopicStatus
from zerknij.core.views import is_view_topic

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
    """Display board over USB (ESP display plan, D4): no content, only the link state."""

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
        # A view is not a source: it mirrors its source's error (a failure of its own is logged
        # as `view_failed`), so listing it would count one failure twice.
        if name == "health" or is_view_topic(name):
            continue
        has_data = state.status in (TopicStatus.OK, TopicStatus.STALE)
        # `error` passes through unchanged (spec §5.4), also for topics that the gate hides while
        # locked: `health` is then visible, so the message must satisfy the `SourceFailure` contract
        # (no content and no secrets).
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
        # Volatile topic -> (status, error) from the last rebuild or the last seen change.
        self._volatile_seen: dict[str, tuple[TopicStatus, TopicError | None]] = {}

    def _remember_volatile(self) -> None:
        self._volatile_seen = {
            name: (state.status, state.error)
            for name, state in self._store.snapshot().items()
            if self._store.is_volatile(name) and not is_view_topic(name)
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
        """Returns after a change of another topic, a change of lock detection, extension state or
        USB display state, or after `period_s`.

        Topic changes within `debounce_s` of the first one go into a single rebuild. Lock detection
        (a read from `SessionSource`), extension state (hubs) and USB display state (the link) are
        not topics, so we check them every `debounce_s`. A change of a volatile topic (e.g.
        `system` every 2 s) counts only when it changes the (`status`, `error`) pair: otherwise
        `health` would go to clients on every read, also while locked.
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
        """Returns after a change of a regular topic or of the (`status`, `error`) pair of a
        volatile topic.
        """
        while True:
            batch = await subscription.next_batch()
            relevant = False
            for name, state in batch.items():
                if name == "health" or is_view_topic(name):  # views are not listed in `health`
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
    """Absorbs changes for `seconds`: all go into one rebuild, with no additional one."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while (remaining := deadline - loop.time()) > 0:
        try:
            await asyncio.wait_for(subscription.next_batch(), remaining)
        except TimeoutError:
            return
