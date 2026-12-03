"""The `layout` topic's source (layouts spec §7): the resolved layout, computed at start and
again on every reload (layout editor spec §6)."""

import asyncio

import structlog

from zerknij.catalog import TopicCatalog
from zerknij.core.store import StateStore
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import TopicStatus
from zerknij.layout.config import CarouselConfig, LayoutConfig
from zerknij.layout.model import LayoutCarousel, LayoutData
from zerknij.layout.resolve import resolve

__all__ = ["LayoutSource"]

log = structlog.get_logger(__name__)


class LayoutSource(EventSource):
    """Publishes `resolve(config, catalog, ...)` with the `carousel` key at start, then again after
    each `reload`.

    The source runs after the daemon is assembled, so the store knows every topic: modules,
    their disabled topics and the views. A save of the settings panel that changes only the
    `layout` and `carousel` keys hands the new keys to `reload` instead of restarting the daemon
    (any other config change still restarts it, so the set of enabled modules is the one the
    daemon started with).
    A resolved layout equal to the last published one is not published again. A failure of
    `resolve` is a bug: nothing is published (the topic keeps the last layout, or stays `error`
    at start), and only the exception class is logged (the layout comes from the config).
    """

    topic = "layout"
    volatile = True

    def __init__(
        self,
        config: LayoutConfig | None,
        catalog: TopicCatalog,
        store: StateStore,
        carousel: CarouselConfig | None = None,
    ) -> None:
        self._config = config
        self._carousel = carousel or CarouselConfig()
        self._catalog = catalog
        self._store = store
        self._last: LayoutData | None = None
        self._reloaded = asyncio.Event()

    def reload(self, config: LayoutConfig | None, carousel: CarouselConfig | None = None) -> None:
        """Resolve `config` (None: the composed default) with `carousel` (None: the current one)
        and publish it when it differs from the last published layout. Called on the event loop's
        thread; a reload before the first run is picked up by that run, and of several reloads in
        a row only the newest counts."""
        self._config = config
        if carousel is not None:
            self._carousel = carousel
        self._reloaded.set()

    def _registered(self, topic: str) -> bool:
        return self._store.get(topic) is not None

    def _enabled(self, topic: str) -> bool:
        state = self._store.get(topic)
        return state is not None and state.status != TopicStatus.DISABLED

    def _publish(self, ctx: SourceContext) -> None:
        try:
            data = resolve(self._config, self._catalog, self._enabled, self._registered)
            carousel = LayoutCarousel(
                auto_advance=self._carousel.auto_advance, interval_s=self._carousel.interval
            )
            data = data.model_copy(update={"carousel": carousel})
        except Exception as exc:
            log.error("layout_failed", error=type(exc).__name__)
            return
        if data != self._last:
            ctx.publish(data)
            self._last = data

    async def run(self, ctx: SourceContext) -> None:
        # A run restarted by the supervisor (after a crash the topic is `stale` or `error`)
        # publishes again.
        self._last = None
        # Not returning: the supervisor would report a finished source and restart it.
        while True:
            # The newest config is in `_config` already (a reload before the first run too).
            self._reloaded.clear()
            self._publish(ctx)
            await self._reloaded.wait()
