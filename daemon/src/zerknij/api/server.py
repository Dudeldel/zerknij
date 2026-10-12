"""The daemon's HTTP/WS server (spec §5.1).

HTTP responses are built in the handler with the session state read in the same loop step, and
aiohttp writes them to the transport before it yields control to the loop (no response compression).
"""

import json
from collections.abc import Sequence
from typing import Any

from aiohttp import web

from zerknij.api.auth import API_TOKEN_KEY, auth_middleware
from zerknij.api.clients import CLOSE_ALL_TIMEOUT_S, ClientHub, project_action_result
from zerknij.api.protocol import ActionMsg, ActionResultMsg

# HTTP code for errors of actions invoked through POST /api/v1/actions/{name}.
HTTP_STATUS_BY_ERROR = {
    "locked": 423,
    "unknown_action": 404,
    "not_found": 404,
    "invalid_params": 400,
    "busy": 409,
    "timeout": 504,
    "no_ticket_in_branch": 404,
}

# This long AppRunner waits on stop for ongoing HTTP requests before cancelling them, and the same
# again at the end for the cancelled ones (aiohttp RequestHandler.shutdown).
SHUTDOWN_TIMEOUT_S = 0.25
# Upper bound of `ApiServer.stop`. Together with Supervisor.stop it fits in the 5 s from spec §11.
STOP_MAX_S = CLOSE_ALL_TIMEOUT_S + 2 * SHUTDOWN_TIMEOUT_S


def error_response(code: str, message: str, *, status: int) -> web.Response:
    """HTTP error in the format `{"ok": false, "error": {"code", "message"}}`."""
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
    """API application. `extra_routes` (e.g. `/hooks/claude`) go through the same token."""
    app = web.Application(middlewares=[auth_middleware(token)])
    app[API_TOKEN_KEY] = token

    async def state(_request: web.Request) -> web.Response:
        projected = hub.projected(active=hub.active())
        topics = {name: s.model_dump(mode="json") for name, s in projected.items()}
        return web.json_response({"topics": topics})

    async def action(request: web.Request) -> web.Response:
        name = request.match_info["name"]
        if not hub.active():
            # Spec §6: outside `active` every action gets `locked`, even with a wrong body, so we do
            # not read the body. The registry rejects the action before it checks the parameters.
            return _action_response(await hub.invoke(ActionMsg(id="http", name=name)))
        params: Any = {}
        if request.can_read_body:
            try:
                # Bytes, not text(): JSON is UTF-8 (RFC 8259), and an unknown charset from the
                # header would give LookupError. ValueError covers JSONDecodeError and
                # UnicodeDecodeError.
                params = json.loads(await request.read())
            except (ValueError, RecursionError):
                return error_response("bad_message", "Niepoprawny JSON", status=400)
        if not isinstance(params, dict):
            return error_response("invalid_params", "Oczekiwano obiektu", status=400)
        result = await hub.invoke(ActionMsg(id="http", name=name, params=params))
        # Gate at response time, not at call time: the action may have finished after locking.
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
        """Listening on `host:port`. An error (e.g. the port is taken) leaves the runner cleaned
        up.
        """
        await self._runner.setup()
        try:
            await web.TCPSite(self._runner, self._host, self._port).start()
        except Exception:
            await self._runner.cleanup()
            raise

    @property
    def bound_port(self) -> int:
        """Actual port after `start()` (useful with `listen: 127.0.0.1:0` in tests)."""
        return int(self._runner.addresses[0][1])

    async def stop(self) -> None:
        """WS clients (snapshot with hidden content, 4001), then HTTP; at most `STOP_MAX_S`."""
        await self._hub.close_all()
        await self._runner.cleanup()
