"""`discord` topic (daemon spec §7.17): Discord app notifications from the notification monitor.

The platform's `NotificationMonitor` reports notifications, badge counts and connections of every
application; the source keeps the connections whose process is `DISCORD_COMM`.

The logic (parsing `summary`, the state machine) is in `discord_logic`. Conversation names,
senders and texts are private: logs carry only numbers, booleans and exception class names.
"""

import asyncio

import structlog

from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import ErrorKind
from zerknij.platform.notifications import (
    NameAppeared,
    NotificationInput,
    NotificationMonitor,
    NotificationMonitorError,
)
from zerknij.sources.discord_logic import (
    DISCORD_COMM,
    TOPIC,
    DiscordData,
    DiscordState,
)

log = structlog.get_logger(__name__)


def monitor_failure(exc: NotificationMonitorError) -> SourceFailure:
    return SourceFailure(ErrorKind.UNAVAILABLE, exc.message)


class DiscordSource(EventSource):
    topic = TOPIC
    # The list lives only in memory: after a daemon restart it is empty until the next message.
    volatile = True

    def __init__(self, *, max_items: int, monitor: NotificationMonitor) -> None:
        self._max_items = max_items
        self._monitor = monitor

    async def run(self, ctx: SourceContext) -> None:
        # A restart (error, reconnect) starts from an empty state (finding 8).
        state = DiscordState(max_items=self._max_items)
        # `None` in the queue: the monitor has reported every connection from its start.
        queue: asyncio.Queue[NotificationInput | None] = asyncio.Queue()
        tasks = [
            asyncio.create_task(
                self._monitor.watch(queue.put_nowait, ready=lambda: queue.put_nowait(None))
            ),
            asyncio.create_task(self._serve(ctx, queue, state)),
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                try:
                    task.result()
                except NotificationMonitorError as exc:
                    raise monitor_failure(exc) from None
            raise SourceFailure(ErrorKind.INTERNAL, "Monitor Discorda zakończył się")
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _is_discord(self, name: str) -> bool:
        """Whether connection `name` belongs to a Discord process; a vanished connection does
        not."""
        try:
            return await self._monitor.process_name(name) == DISCORD_COMM
        except NotificationMonitorError as exc:
            raise monitor_failure(exc) from None

    async def _serve(
        self,
        ctx: SourceContext,
        queue: asyncio.Queue[NotificationInput | None],
        state: DiscordState,
    ) -> None:
        """Connections from the monitor's start, the first publication, then inputs one by one."""
        last: DiscordData | None = None
        while True:
            item = await queue.get()
            if item is None:
                log.info("discord_monitor_started", connections=len(state.connections))
                last = state.data()
                self._publish(ctx, last, None)
                continue
            try:
                if not await self._handle(ctx, state, item) or last is None:
                    continue
                data = state.data()
                if data != last:
                    self._publish(ctx, data, last)
                    last = data
            except SourceFailure:
                raise
            except Exception as exc:
                # Only the class name: the exception message may carry message content.
                log.warning("discord_message_failed", error=type(exc).__name__)

    async def _handle(
        self, ctx: SourceContext, state: DiscordState, item: NotificationInput
    ) -> bool:
        """Handling of one monitor input; `False` when certainly nothing changed."""
        if isinstance(item, NameAppeared):
            # Recognition before the next input: the first `Notify` of a new Discord is not lost.
            if item.name in state.connections or not await self._is_discord(item.name):
                return False
            state.add_connection(item.name)
            return True
        new_item = state.apply(item, ctx.clock.now())
        if new_item is not None:
            ctx.emit("new_item", {"topic": TOPIC, "id": new_item.id, "title": new_item.title})
        return True

    @staticmethod
    def _publish(ctx: SourceContext, data: DiscordData, previous: DiscordData | None) -> None:
        ctx.publish(data)
        if previous is None or previous.running != data.running:
            log.info("discord_running", running=data.running)
