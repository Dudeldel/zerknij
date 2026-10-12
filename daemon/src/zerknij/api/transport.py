"""Transport klienta: to, po czym `ClientConnection` rozmawia z ekranem (WebSocket albo USB).

Kontrakt fail-closed (spec daemona §6): `ClientConnection.send` buduje wiadomość ze stanem
sesji odczytanym pod blokadą wysyłki i od razu woła `send_text`. Transport musi wpisać
całe bajty wiadomości do swojego bufora wyjściowego, zanim coroutine `send_text` pierwszy
raz odda sterowanie pętli; czekać (drain, przepływ) wolno dopiero potem. Transport, który
oddaje sterowanie przed wpisem (np. kompresja w executorze i blokada kompresora writera,
kolejka z osobnym zadaniem piszącym), łamie bramkę: wiadomość zrzutowana przy `active`
mogłaby wyjść po blokadzie ekranu. Bajty, które w chwili blokady już są w buforze, i tak
wyjdą: tego nie da się cofnąć.
"""

from collections.abc import AsyncIterator
from typing import Protocol

from aiohttp import WSMsgType, web


class ClientTransport(Protocol):
    @property
    def closed(self) -> bool:
        """Transport zamknięty przez którąkolwiek stronę; wysyłka już nic nie da."""
        ...

    @property
    def close_code(self) -> int | None:
        """Kod zamknięcia (jak w WS), `None` przed zamknięciem albo bez kodu."""
        ...

    async def send_text(self, data: str) -> None:
        """Jedna wiadomość protokołu.

        Bajty trafiają do bufora transportu przed pierwszym oddaniem sterowania (kontrakt
        fail-closed w opisie modułu). Zamknięty transport daje `ConnectionError`.
        """
        ...

    def receive(self) -> AsyncIterator[str | bytes]:
        """Wiadomości od klienta: tekst albo bajty. Kończy się przy zamknięciu transportu."""
        ...

    async def close(self, code: int, message: bytes = b"") -> None:
        """Zamyka transport z kodem (jak w WS). Ponowne zamknięcie nic nie robi."""
        ...


class WsTransport:
    """WebSocket aiohttp jako transport klienta.

    Wymaga odpowiedzi bez permessage-deflate (`ClientHub.handle`): ramki powyżej 16 KiB
    aiohttp kompresuje w executorze (pod blokadą kompresora writera), więc przed wpisem do
    bufora byłby `await`.
    """

    def __init__(self, ws: web.WebSocketResponse) -> None:
        self._ws = ws

    @property
    def closed(self) -> bool:
        return self._ws.closed

    @property
    def close_code(self) -> int | None:
        return self._ws.close_code

    async def send_text(self, data: str) -> None:
        if self._ws.closed:
            raise ConnectionResetError("WebSocket zamknięty")
        # Bez kompresji `send_str` wpisuje ramkę do transportu przed pierwszym `await`
        # (czeka dopiero na drain).
        await self._ws.send_str(data)

    async def receive(self) -> AsyncIterator[str | bytes]:
        # Iteracja kończy się na CLOSE/CLOSING/CLOSED; pozostałe typy (np. ERROR) pomijane.
        async for frame in self._ws:
            if frame.type == WSMsgType.TEXT:
                yield frame.data
            elif frame.type == WSMsgType.BINARY:
                yield frame.data

    async def close(self, code: int, message: bytes = b"") -> None:
        await self._ws.close(code=code, message=message)
