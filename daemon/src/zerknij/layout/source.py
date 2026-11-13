"""The `layout` topic's source (layouts spec §7): the resolved layout, computed once at start."""

import asyncio

import structlog

from zerknij.catalog import TopicCatalog
from zerknij.core.store import StateStore
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import TopicStatus
from zerknij.layout.config import LayoutConfig
from zerknij.layout.resolve import resolve

__all__ = ["LayoutSource"]

log = structlog.get_logger(__name__)


class LayoutSource(EventSource):
    """Publishes `resolve(config, catalog, ...)` once, then waits until cancelled.

    The source runs after the daemon is assembled, so the store knows every topic: modules,
    their disabled topics and the views. A config change restarts the daemon, so the layout
    needs no recomputation. A failure of `resolve` is a bug: nothing is published, the topic
    stays `error`, and only the exception class is logged (the layout comes from the config).
    """

    topic = "layout"
    volatile = True

    def __init__(
        self, config: LayoutConfig | None, catalog: TopicCatalog, store: StateStore
    ) -> None:
        self._config = config
        self._catalog = catalog
        self._store = store

    def _registered(self, topic: str) -> bool:
        return self._store.get(topic) is not None

    def _enabled(self, topic: str) -> bool:
        state = self._store.get(topic)
        return state is not None and state.status != TopicStatus.DISABLED

    async def run(self, ctx: SourceContext) -> None:
        try:
            data = resolve(self._config, self._catalog, self._enabled, self._registered)
        except Exception as exc:
            log.error("layout_failed", error=type(exc).__name__)
        else:
            ctx.publish(data)
        # Not returning: the supervisor would report a finished source and restart it.
        await asyncio.Event().wait()
