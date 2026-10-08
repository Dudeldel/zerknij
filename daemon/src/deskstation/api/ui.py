"""Trasa `GET /ui/` (ekran, spec display §3.2): jeden plik `index.html` zbudowanego display.

Token sprawdza middleware z `build_app` (w adresie `?token=` albo w nagłówku), więc handler nie
widzi żądań bez tokenu. Plik jest czytany przy każdym żądaniu: przebudowanie display nie wymaga
restartu daemona. Inne ścieżki pod `/ui/` to 404; nic poza tym jednym plikiem nie jest serwowane.
"""

import asyncio
from pathlib import Path

from aiohttp import web

from deskstation.api.server import error_response

UI_PATHS = ("/ui/", "/ui/index.html")
MISSING_UI_MESSAGE = "Brak klienta ekranu: ustaw ui.dir w config.yaml i zbuduj display"
UNKNOWN_UI_PATH_MESSAGE = "Nie ma takiego zasobu ekranu"


def ui_routes(index: Path | None) -> list[web.RouteDef]:
    """Trasy `/ui/` dla `build_app(extra_routes=…)`; `index` to `ui.dir/index.html` albo `None`."""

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
