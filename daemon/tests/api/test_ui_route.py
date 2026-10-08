"""Trasa `/ui/` (ekran, zadanie 6): jeden plik `index.html`, token jak na każdym endpoincie."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient

from deskstation.api.clients import ClientHub
from deskstation.api.server import build_app
from deskstation.api.ui import MISSING_UI_MESSAGE, ui_routes
from deskstation.config import Config, UiConfig
from deskstation.core.actions import ActionRegistry
from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.privacy import PrivacyGate
from deskstation.core.store import StateStore
from tests.helpers.clock import FakeClock
from tests.helpers.fake_dbus import export_desktop
from tests.test_app import AUTH, TOKEN, make_daemon

HTML = "<!doctype html><title>Ekran</title><p>zażółć gęślą jaźń</p>\n"
NOT_FOUND = {"ok": False, "error": {"code": "not_found", "message": MISSING_UI_MESSAGE}}

AiohttpClient = Callable[[web.Application], Awaitable[TestClient[Any, Any]]]


def make_hub() -> ClientHub:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    return ClientHub(
        store, EventBus(clock), PrivacyGate(show_counts=True), ActionRegistry(), version="test"
    )


async def make_client(aiohttp_client: AiohttpClient, index: Path | None) -> TestClient[Any, Any]:
    app = build_app(make_hub(), TOKEN, extra_routes=ui_routes(index))
    return await aiohttp_client(app)


@pytest.fixture
def index(tmp_path: Path) -> Path:
    path = tmp_path / "build-web" / "index.html"
    path.parent.mkdir()
    path.write_text(HTML, encoding="utf-8")
    return path


@pytest.mark.parametrize("path", ["/ui/", "/ui/index.html"])
async def test_serves_index_with_token_in_query(
    aiohttp_client: AiohttpClient, index: Path, path: str
) -> None:
    client = await make_client(aiohttp_client, index)
    response = await client.get(f"{path}?token={TOKEN}")
    assert response.status == 200
    assert await response.text() == HTML
    assert response.headers["Content-Type"] == "text/html; charset=utf-8"
    assert response.headers["Cache-Control"] == "no-store"
    # Token jest w adresie strony: bez nagłówka Referer przy ewentualnych żądaniach zewnętrznych.
    assert response.headers["Referrer-Policy"] == "no-referrer"


async def test_accepts_bearer_header(aiohttp_client: AiohttpClient, index: Path) -> None:
    client = await make_client(aiohttp_client, index)
    assert (await client.get("/ui/", headers=AUTH)).status == 200


async def test_requires_token(aiohttp_client: AiohttpClient, index: Path) -> None:
    client = await make_client(aiohttp_client, index)
    assert (await client.get("/ui/")).status == 401
    assert (await client.get("/ui/?token=zly")).status == 401
    assert (await client.get("/ui/index.html")).status == 401


@pytest.mark.parametrize(
    "path", ["/ui/../config.yaml", "/ui/x.js", "/ui/sub/index.html", "/ui/index.html/", "/ui"]
)
async def test_other_paths_are_404(
    aiohttp_client: AiohttpClient, index: Path, tmp_path: Path, path: str
) -> None:
    (tmp_path / "build-web" / "x.js").write_text("alert(1)", encoding="utf-8")
    (tmp_path / "config.yaml").write_text("secret: 1\n", encoding="utf-8")
    client = await make_client(aiohttp_client, index)
    response = await client.get(path, params={"token": TOKEN})
    assert response.status == 404
    assert "secret" not in await response.text()


async def test_raw_dotdot_path_is_404(aiohttp_client: AiohttpClient, index: Path) -> None:
    # Klient testowy normalizuje adres, więc ścieżkę z `..` wysyłamy surowo przez gniazdo.
    client = await make_client(aiohttp_client, index)
    reader, writer = await asyncio.open_connection(client.host, client.port)
    try:
        request = f"GET /ui/../config.yaml?token={TOKEN} HTTP/1.1\r\nHost: x\r\n\r\n"
        writer.write(request.encode())
        status_line = await asyncio.wait_for(reader.readline(), 2)
    finally:
        writer.close()
    assert status_line.split()[1] == b"404"


async def test_unconfigured_dir_is_404_with_message(aiohttp_client: AiohttpClient) -> None:
    client = await make_client(aiohttp_client, None)
    response = await client.get(f"/ui/?token={TOKEN}")
    assert response.status == 404
    assert await response.json() == NOT_FOUND


async def test_missing_file_is_404_with_message(
    aiohttp_client: AiohttpClient, tmp_path: Path
) -> None:
    client = await make_client(aiohttp_client, tmp_path / "nie-ma" / "index.html")
    response = await client.get(f"/ui/index.html?token={TOKEN}")
    assert response.status == 404
    assert await response.json() == NOT_FOUND


async def test_unconfigured_without_token_is_still_401(aiohttp_client: AiohttpClient) -> None:
    client = await make_client(aiohttp_client, None)
    assert (await client.get("/ui/")).status == 401


async def test_file_is_read_per_request(aiohttp_client: AiohttpClient, index: Path) -> None:
    client = await make_client(aiohttp_client, index)
    assert await (await client.get("/ui/", headers=AUTH)).text() == HTML
    # Przebudowanie display bez restartu daemona.
    await asyncio.to_thread(index.write_text, "nowa wersja", encoding="utf-8")
    assert await (await client.get("/ui/", headers=AUTH)).text() == "nowa wersja"


async def test_daemon_serves_ui_dir_from_config(private_bus: str, tmp_path: Path) -> None:
    await export_desktop(private_bus)
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text(HTML, encoding="utf-8")
    daemon = make_daemon(private_bus, tmp_path / "state.db", ui=UiConfig(dir=web_dir))
    await daemon.start()
    try:
        base = f"http://127.0.0.1:{daemon.server.bound_port}"
        async with aiohttp.ClientSession() as http:
            async with http.get(f"{base}/ui/") as refused:
                assert refused.status == 401
            async with http.get(f"{base}/ui/", params={"token": TOKEN}) as response:
                assert response.status == 200
                assert await response.text() == HTML
    finally:
        await daemon.stop()


def test_config_default_has_no_ui_dir() -> None:
    assert Config().ui.dir is None
