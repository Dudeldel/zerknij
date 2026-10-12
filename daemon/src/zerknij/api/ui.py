"""`GET /ui/` route (display, spec display §3.2): the single `index.html` file of the built display.

The token is checked by the middleware from `build_app` (in the `?token=` address or in a header),
so the handler does not see requests without a token. The file is read on every request: rebuilding
the display does not require a daemon restart. Other paths under `/ui/` are 404; nothing besides
that one file is served.
"""

import asyncio
from pathlib import Path

from aiohttp import web

from zerknij.api.server import error_response

UI_PATHS = ("/ui/", "/ui/index.html")
MISSING_UI_MESSAGE = "Brak klienta ekranu: ustaw ui.dir w config.yaml i zbuduj display"
UNKNOWN_UI_PATH_MESSAGE = "Nie ma takiego zasobu ekranu"


def ui_routes(index: Path | None) -> list[web.RouteDef]:
    """`/ui/` routes for `build_app(extra_routes=…)`; `index` is `ui.dir/index.html` or `None`."""

    async def serve(_request: web.Request) -> web.StreamResponse:
        if index is None:
            return error_response("not_found", MISSING_UI_MESSAGE, status=404)
        try:
            body = await asyncio.to_thread(index.read_bytes)
        except OSError:
            return error_response("not_found", MISSING_UI_MESSAGE, status=404)
        return web.Response(
            body=body,
            content_type="text/html",
            charset="utf-8",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    async def unknown(_request: web.Request) -> web.StreamResponse:
        return error_response("not_found", UNKNOWN_UI_PATH_MESSAGE, status=404)

    return [
        *(web.get(path, serve) for path in UI_PATHS),
        web.get("/ui/{tail:.*}", unknown),
    ]
