"""`mic` topic (spec §7.14): mute state of the default microphone from `pactl`.

The source holds `pactl subscribe` and, after `source` and `server` events, reads the state
through `pactl`. No events for `CHECK_INTERVAL_S` forces a check read. Error messages come
from `PactlError` (constants only), so they may reach `health` while locked.
"""

import asyncio
from typing import Literal

import structlog
from pydantic import BaseModel

from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import ErrorKind
from zerknij.integrations.pactl import (
    PactlError,
    PactlSubscription,
    get_default_source,
    get_source_mute,
    is_relevant_event,
    set_source_mute,
)

log = structlog.get_logger(__name__)

CHECK_INTERVAL_S = 30.0


class MicData(BaseModel):
    muted: bool
    source: str


class MicSource(EventSource):
    topic = "mic"

    def __init__(self, *, check_interval_s: float = CHECK_INTERVAL_S) -> None:
        self._check_interval_s = check_interval_s
        self._ctx: SourceContext | None = None
        # Reads and publications go one after another: a later read must not be replaced by an older
        # one.
        self._lock = asyncio.Lock()
        self._last: MicData | None = None
        self._failed = False

    async def _read(self) -> MicData:
        source = await get_default_source()
        muted = await get_source_mute()
        return MicData(muted=muted, source=source)

    def _publish(self, data: MicData) -> None:
        ctx = self._ctx
        if ctx is not None and (data != self._last or self._failed):
            ctx.publish(data)
            self._failed = False
        self._last = data

    async def _refresh(self, ctx: SourceContext) -> None:
        async with self._lock:
            try:
                data = await self._read()
            except PactlError as exc:
                # The next event or check tries again.
                ctx.fail(ErrorKind.UNAVAILABLE, exc.message)
                self._failed = True
                return
            self._publish(data)

    async def run(self, ctx: SourceContext) -> None:
        self._ctx = ctx
        self._last = None
        self._failed = False
        try:
            # Subscription first, then the first read: a change after the subscription starts is not
            # lost. The only gap is the start of the `subscribe` process (not yet connected to the
            # server), and the periodic check closes it.
            async with PactlSubscription() as subscription:
                loop = asyncio.get_running_loop()
                await self._refresh(ctx)
                deadline = loop.time() + self._check_interval_s
                while True:
                    try:
                        async with asyncio.timeout_at(deadline):
                            line = await subscription.readline()
                    except TimeoutError:
                        line = ""  # no events: check read
                        relevant = True
                    else:
                        if line is None:
                            code = subscription.returncode
                            detail = "brak kodu wyjścia" if code is None else f"kod {code}"
                            raise SourceFailure(
                                ErrorKind.UNAVAILABLE, f"pactl subscribe zakończył się ({detail})"
                            )
                        relevant = is_relevant_event(line)
                        if relevant:
                            # A burst of events is one read: the rest of the buffer is already
                            # redundant.
                            await subscription.drain_ready()
                    if relevant:
                        await self._refresh(ctx)
                        deadline = loop.time() + self._check_interval_s
        except PactlError as exc:  # only a missing program at subscription start
            raise SourceFailure(ErrorKind.UNAVAILABLE, exc.message) from exc
        finally:
            self._ctx = None

    async def set_mute(self, value: bool | Literal["toggle"]) -> bool:
        """Sets the mute state, reads the state and (when `run` is running) publishes at once;
        returns `muted`.
        """
        async with self._lock:
            await set_source_mute(value)
            data = await self._read()
            self._publish(data)
        return data.muted
