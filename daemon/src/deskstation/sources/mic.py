"""Temat `mic` (spec §7.14): wyciszenie domyślnego mikrofonu z `pactl`.

Źródło trzyma `pactl subscribe` i po zdarzeniach `source` i `server` czyta stan przez `pactl`.
Brak zdarzeń przez `CHECK_INTERVAL_S` wymusza odczyt kontrolny. Komunikaty błędów pochodzą z
`PactlError` (same stałe), więc mogą trafić do `health` przy blokadzie.
"""

import asyncio
from typing import Literal

import structlog
from pydantic import BaseModel

from deskstation.core.errors import SourceFailure
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.core.topics import ErrorKind
from deskstation.integrations.pactl import (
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
        # Odczyty i publikacje idą po kolei: późniejszy odczyt nie może zostać zastąpiony starszym.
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
                # Następne zdarzenie albo kontrola próbuje ponownie.
                ctx.fail(ErrorKind.UNAVAILABLE, exc.message)
                self._failed = True
                return
            self._publish(data)

    async def run(self, ctx: SourceContext) -> None:
        self._ctx = ctx
        self._last = None
        self._failed = False
        try:
            # Najpierw subskrypcja, potem pierwszy odczyt: zmiana po starcie subskrypcji nie
            # przepadnie. Lukę zostawia tylko start procesu `subscribe` (jeszcze bez połączenia
            # z serwerem), a tę domyka kontrola okresowa.
            async with PactlSubscription() as subscription:
                loop = asyncio.get_running_loop()
                await self._refresh(ctx)
                deadline = loop.time() + self._check_interval_s
                while True:
                    try:
                        async with asyncio.timeout_at(deadline):
                            line = await subscription.readline()
                    except TimeoutError:
                        line = ""  # brak zdarzeń: odczyt kontrolny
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
                            # Seria zdarzeń to jeden odczyt: reszta bufora jest już zbędna.
                            await subscription.drain_ready()
                    if relevant:
                        await self._refresh(ctx)
                        deadline = loop.time() + self._check_interval_s
        except PactlError as exc:  # tylko brak programu przy starcie subskrypcji
            raise SourceFailure(ErrorKind.UNAVAILABLE, exc.message) from exc
        finally:
            self._ctx = None

    async def set_mute(self, value: bool | Literal["toggle"]) -> bool:
        """Ustawia wyciszenie, czyta stan i (gdy `run` działa) publikuje od razu; zwraca `muted`."""
        async with self._lock:
            await set_source_mute(value)
            data = await self._read()
            self._publish(data)
        return data.muted
