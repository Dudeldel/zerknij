"""`mic` topic (spec §7.14): mute state of the default microphone.

The source watches the platform `Microphone` for changes and, after each one, reads the state.
No changes for `CHECK_INTERVAL_S` forces a check read. Error messages come from
`MicrophoneError` (constants only), so they may reach `health` while locked.
"""

import asyncio
from typing import Literal

import structlog
from pydantic import BaseModel

from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import ErrorKind
from zerknij.platform.microphone import Microphone, MicrophoneError

log = structlog.get_logger(__name__)

CHECK_INTERVAL_S = 30.0


class MicData(BaseModel):
    muted: bool
    source: str


class MicSource(EventSource):
    topic = "mic"

    def __init__(
        self, microphone: Microphone, *, check_interval_s: float = CHECK_INTERVAL_S
    ) -> None:
        self._microphone = microphone
        self._check_interval_s = check_interval_s
        self._ctx: SourceContext | None = None
        # Reads and publications go one after another: a later read must not be replaced by an older
        # one.
        self._lock = asyncio.Lock()
        self._last: MicData | None = None
        self._failed = False

    async def _read(self) -> MicData:
        source = await self._microphone.default_source()
        muted = await self._microphone.is_muted()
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
            except MicrophoneError as exc:
                # The next change or check tries again.
                ctx.fail(ErrorKind.UNAVAILABLE, exc.message)
                self._failed = True
                return
            self._publish(data)

    async def run(self, ctx: SourceContext) -> None:
        self._ctx = ctx
        self._last = None
        self._failed = False
        try:
            # Watch first, then the first read: a change after the watch starts is not lost. The
            # only gap is the start of the watcher (not yet connected to the server), and the
            # periodic check closes it.
            async with self._microphone.changes() as changes:
                loop = asyncio.get_running_loop()
                await self._refresh(ctx)
                deadline = loop.time() + self._check_interval_s
                while True:
                    try:
                        async with asyncio.timeout_at(deadline):
                            await anext(changes)
                    except TimeoutError:
                        pass  # no changes: check read
                    except StopAsyncIteration:
                        break  # the watcher ended: leaving `changes` raises MicrophoneError
                    await self._refresh(ctx)
                    deadline = loop.time() + self._check_interval_s
        except MicrophoneError as exc:
            raise SourceFailure(ErrorKind.UNAVAILABLE, exc.message) from exc
        finally:
            self._ctx = None

    async def set_mute(self, value: bool | Literal["toggle"]) -> bool:
        """Sets the mute state, reads the state and (when `run` is running) publishes at once;
        returns `muted`.
        """
        async with self._lock:
            await self._microphone.set_muted(value)
            data = await self._read()
            self._publish(data)
        return data.muted
