"""Serwer HTTP/WS daemona (spec §5.1).

Odpowiedzi HTTP powstają w handlerze ze stanem sesji odczytanym w tym samym kroku pętli,
a aiohttp zapisuje je do transportu, zanim odda sterowanie pętli (bez kompresji odpowiedzi).
"""

import json
from collections.abc import Sequence
from typing import Any

from aiohttp import web

from deskstation.api.auth import API_TOKEN_KEY, auth_middleware
from deskstation.api.clients import CLOSE_ALL_TIMEOUT_S, ClientHub, project_action_result
from deskstation.api.protocol import ActionMsg, ActionResultMsg

# Kod HTTP dla błędów akcji wywoływanych przez POST /api/v1/actions/{name}.
HTTP_STATUS_BY_ERROR = {
    "locked": 423,
    "unknown_action": 404,
    "not_found": 404,
    "invalid_params": 400,
    "busy": 409,
    "timeout": 504,
    "no_ticket_in_branch": 404,
}

# Tyle AppRunner czeka przy zatrzymaniu na trwające żądania HTTP, zanim je anuluje, i drugi raz
# tyle na koniec anulowanych (aiohttp RequestHandler.shutdown).
SHUTDOWN_TIMEOUT_S = 0.25
# Górna granica `ApiServer.stop`. Razem z Supervisor.stop mieści się w 5 s ze spec §11.
STOP_MAX_S = CLOSE_ALL_TIMEOUT_S + 2 * SHUTDOWN_TIMEOUT_S


def error_response(code: str, message: str, *, status: int) -> web.Response:
    """Błąd HTTP w formacie `{"ok": false, "error": {"code", "message"}}`."""
    return web.json_response(
        {"ok": False, "error": {"code": code, "message": message}}, status=status
    )


def _action_response(result: ActionResultMsg) -> web.Response:
    status = 200
    if result.error is not None:
        status = HTTP_STATUS_BY_ERROR.get(result.error.code, 502)
    body = result.model_dump(mode="json", exclude={"v", "type", "id"})
    return web.json_response(body, status=status)


def build_app(
    hub: ClientHub, token: str, *, extra_routes: Sequence[web.RouteDef] = ()
) -> web.Application:
    """Aplikacja API. `extra_routes` (np. `/hooks/claude`) przechodzą przez ten sam token."""
    app = web.Application(middlewares=[auth_middleware(token)])
    app[API_TOKEN_KEY] = token

    async def state(_request: web.Request) -> web.Response:
        projected = hub.projected(active=hub.active())
        topics = {name: s.model_dump(mode="json") for name, s in projected.items()}
        return web.json_response({"topics": topics})

    async def action(request: web.Request) -> web.Response:
        name = request.match_info["name"]
        if not hub.active():
            # Spec §6: poza `active` każda akcja dostaje `locked`, także z błędnym ciałem, więc
            # ciała nie czytamy. Rejestr odrzuca akcję, zanim sprawdzi parametry.
            return _action_response(await hub.invoke(ActionMsg(id="http", name=name)))
        params: Any = {}
        if request.can_read_body:
            try:
                # Bajty, nie text(): JSON to UTF-8 (RFC 8259), a nieznany charset z nagłówka
                # dałby LookupError. ValueError obejmuje JSONDecodeError i UnicodeDecodeError.
                params = json.loads(await request.read())
            except (ValueError, RecursionError):
                return error_response("bad_message", "Niepoprawny JSON", status=400)
        if not isinstance(params, dict):
            return error_response("invalid_params", "Oczekiwano obiektu", status=400)
        result = await hub.invoke(ActionMsg(id="http", name=name, params=params))
        # Bramka w chwili odpowiedzi, nie wywołania: akcja mogła skończyć się po blokadzie.
        return _action_response(project_action_result(result, hub.active()))

    app.router.add_get("/api/v1/ws", hub.handle)
    app.router.add_get("/api/v1/state", state)
    app.router.add_post("/api/v1/actions/{name}", action)
    app.router.add_routes(extra_routes)
    return app


class ApiServer:
    def __init__(
        self,
        hub: ClientHub,
        *,
        host: str,
        port: int,
        token: str,
        extra_routes: Sequence[web.RouteDef] = (),
    ) -> None:
        self._hub = hub
        self._host = host
        self._port = port
        self._runner = web.AppRunner(
            build_app(hub, token, extra_routes=extra_routes),
            access_log=None,
            shutdown_timeout=SHUTDOWN_TIMEOUT_S,
        )

    async def start(self) -> None:
        """Nasłuch na `host:port`. Błąd (np. zajęty port) zostawia runner posprzątany."""
        await self._runner.setup()
        try:
            await web.TCPSite(self._runner, self._host, self._port).start()
        except Exception:
            await self._runner.cleanup()
            raise

    @property
    def bound_port(self) -> int:
        """Faktyczny port po `start()` (przydatne przy `listen: 127.0.0.1:0` w testach)."""
        return int(self._runner.addresses[0][1])

    async def stop(self) -> None:
        """Klienci WS (snapshot z ukrytą treścią, 4001), potem HTTP; najwyżej `STOP_MAX_S`."""
        await self._hub.close_all()
        await self._runner.cleanup()
