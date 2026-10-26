"""The settings panel: access (`access`), static files (`static`) and their routes."""

from aiohttp import web
from aiohttp.typedefs import Handler

from zerknij.api.server import error_response
from zerknij.core.clock import Clock
from zerknij.core.i18n import Texts
from zerknij.settings.access import (
    LoginCodes,
    SettingsGuard,
    access_routes,
    oauth_callback_route,
)
from zerknij.settings.api import SettingsApi
from zerknij.settings.static import PanelFiles, load_panel_files

__all__ = ["settings_routes"]

API_PREFIX = "/api/v1/settings/"
NOT_FOUND_MESSAGE = "Nie ma takiego zasobu API ustawień"


def settings_routes(
    *,
    key: bytes,
    clock: Clock,
    texts: Texts,
    listen_host: str,
    panel_files: PanelFiles | None = None,
    api: SettingsApi | None = None,
    codes: LoginCodes | None = None,
) -> list[web.RouteDef]:
    """Every route under `/settings/` and `/api/v1/settings/`, in matching order.

    Only `POST /api/v1/settings/code` keeps the API token; every other route is behind the
    `SettingsGuard`. The catch-alls come last, so any path under the two prefixes gets the guard
    (401 without a cookie) before its 404. Later routes (the settings API, the OAuth callback,
    which needs no cookie) go before the catch-alls. `api` is the settings API (`settings.api`);
    `codes` the login codes, shared with the `settings.open` action.
    """
    panel = panel_files if panel_files is not None else load_panel_files(texts)
    guard = SettingsGuard(key, clock, texts=texts, headers=panel.headers)

    async def api_not_found(_request: web.Request) -> web.StreamResponse:
        return error_response("not_found", NOT_FOUND_MESSAGE, status=404)

    def protect_api(handler: Handler) -> Handler:
        return guard.protect(handler, api=True)

    return [
        *access_routes(guard, codes or LoginCodes(clock), listen_host=listen_host),
        *(api.routes(protect_api) if api is not None else []),
        *([oauth_callback_route(guard, api.wizard.complete)] if api is not None else []),
        web.get("/settings/", guard.protect(panel.index)),
        web.get("/settings/{path:.+}", guard.protect(panel.serve)),
        web.route("*", API_PREFIX + "{tail:.*}", guard.protect(api_not_found, api=True)),
    ]
