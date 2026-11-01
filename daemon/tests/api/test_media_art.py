"""GET /api/v1/media/art: cover art through the daemon for the display (display plan, task 7)."""

import asyncio
import gzip
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx
from aiohttp.test_utils import TestClient

from tests.helpers.clock import FakeClock
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.wait import wait_until
from tests.test_app import AUTH as AUTH_APP
from tests.test_app import make_daemon
from zerknij.api.clients import ClientHub
from zerknij.api.media_art import ART_MAX_BYTES, MediaArt, media_art_routes
from zerknij.api.server import build_app
from zerknij.catalog import full_catalog
from zerknij.core.actions import ActionRegistry
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.http import make_http_client
from zerknij.core.privacy import PrivacyGate
from zerknij.core.store import StateStore
from zerknij.modules.media.source import MediaData
from zerknij.sources.session_logic import SessionData, SessionStateName

pytestmark = pytest.mark.linux_only

TOKEN = "a" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PATH = "/api/v1/media/art"
ART = "https://img.example/cover-1.jpg"
ART_2 = "https://img.example/cover-2.png"
JPEG = b"\xff\xd8\xff" + b"j" * (10 * 1024)

AiohttpClient = Callable[[aiohttp.web.Application], Awaitable[TestClient[Any, Any]]]


@dataclass
class Rig:
    clock: FakeClock
    store: StateStore
    hub: ClientHub

    def session(self, state: SessionStateName) -> None:
        self.store.publish("session", SessionData(state=state, since=self.clock.now()))

    def media(self, art_url: str | None) -> None:
        self.store.publish(
            "media",
            MediaData(
                available=True,
                player="spotify",
                status="playing",
                title="t",
                artist="a",
                album=None,
                art_url=art_url,
            ),
        )


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    clock = FakeClock()
    db = Database(tmp_path / "state.db")
    store = StateStore(db, clock)
    store.register("session")
    store.register("media")
    hub = ClientHub(
        store,
        EventBus(clock),
        PrivacyGate(show_counts=True, policy=full_catalog().privacy()),
        ActionRegistry(),
        version="t",
    )
    yield Rig(clock, store, hub)
    db.close()


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    client = make_http_client()
    yield client
    await client.aclose()


def current_url(rig: Rig) -> Callable[[], str | None]:
    def read() -> str | None:
        state = rig.store.get("media")
        value = None if state is None or state.data is None else state.data.get("art_url")
        return value if isinstance(value, str) else None

    return read


async def make_client(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient
) -> TestClient[Any, Any]:
    art = MediaArt(http, current_url(rig))
    routes = media_art_routes(art, rig.hub.active)
    return await aiohttp_client(build_app(rig.hub, TOKEN, extra_routes=routes))


async def fetch(client: TestClient[Any, Any]) -> tuple[int, dict[str, str], bytes]:
    async with client.get(PATH, headers=AUTH) as response:
        return response.status, dict(response.headers), await response.read()


def error_of(raw: bytes) -> dict[str, Any]:
    body = json.loads(raw)
    assert body["ok"] is False
    error: dict[str, Any] = body["error"]
    return error


def jpeg_response(content: bytes = JPEG, content_type: str = "image/jpeg") -> httpx.Response:
    return httpx.Response(200, content=content, headers={"Content-Type": content_type})


async def test_active_serves_bytes_with_type_and_caches_by_url(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(ART).mock(return_value=jpeg_response())
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)

    status, headers, body = await fetch(client)
    assert (status, body) == (200, JPEG)
    assert headers["Content-Type"] == "image/jpeg"
    assert headers["Cache-Control"] == "no-store"
    assert (await fetch(client))[2] == JPEG
    assert route.call_count == 1


async def test_changed_art_url_fetches_again(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    first = respx_mock.get(ART).mock(return_value=jpeg_response())
    png = b"\x89PNG" + b"p" * 100
    second = respx_mock.get(ART_2).mock(return_value=jpeg_response(png, "image/png"))
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)

    await fetch(client)
    rig.media(ART_2)
    status, headers, body = await fetch(client)
    assert (status, body, headers["Content-Type"]) == (200, png, "image/png")
    assert (first.call_count, second.call_count) == (1, 1)
    # The address change replaced the entry: returning to the first address fetches again.
    rig.media(ART)
    await fetch(client)
    assert first.call_count == 2


@pytest.mark.parametrize("state", ["locked", "logging_out"])
async def test_not_active_is_423_without_any_request(
    aiohttp_client: AiohttpClient,
    rig: Rig,
    http: httpx.AsyncClient,
    respx_mock: respx.MockRouter,
    state: SessionStateName,
) -> None:
    rig.session(state)
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)

    status, _headers, raw = await fetch(client)
    assert status == 423
    assert error_of(raw)["code"] == "locked"
    assert respx_mock.calls.call_count == 0


async def test_unknown_session_is_423(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    assert (await fetch(client))[0] == 423
    assert respx_mock.calls.call_count == 0


async def test_missing_art_url_is_404(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    rig.session("active")
    client = await make_client(aiohttp_client, rig, http)  # media topic without data
    status, _h, raw = await fetch(client)
    assert (status, error_of(raw)["code"], error_of(raw)["message"]) == (
        404,
        "not_found",
        "Brak okładki",
    )
    rig.media(None)
    assert (await fetch(client))[0] == 404
    assert respx_mock.calls.call_count == 0


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://h/a.jpg", "http:///a.jpg", "x"])
async def test_non_http_art_url_is_404_without_request(
    aiohttp_client: AiohttpClient,
    rig: Rig,
    http: httpx.AsyncClient,
    respx_mock: respx.MockRouter,
    url: str,
) -> None:
    rig.session("active")
    rig.media(url)
    client = await make_client(aiohttp_client, rig, http)
    status, _h, raw = await fetch(client)
    assert (status, error_of(raw)["code"]) == (404, "not_found")
    assert respx_mock.calls.call_count == 0


async def test_declared_content_length_over_limit_is_502(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(ART).mock(return_value=jpeg_response(b"x" * (3 * 1024 * 1024)))
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    status, _h, raw = await fetch(client)
    assert status == 502
    assert (error_of(raw)["code"], error_of(raw)["message"]) == ("failed", "Okładka: za duża")


async def test_compressed_response_is_rejected_and_identity_is_requested(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    bomb = gzip.compress(b"\0" * (50 * 1024 * 1024))
    route = respx_mock.get(ART).mock(
        return_value=httpx.Response(
            200, content=bomb, headers={"Content-Type": "image/png", "Content-Encoding": "gzip"}
        )
    )
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    status, _h, raw = await fetch(client)
    assert (status, error_of(raw)["message"]) == (502, "Okładka: nieobsługiwany typ")
    assert route.calls.last.request.headers["Accept-Encoding"] == "identity"


async def test_parallel_requests_make_one_http_request(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(ART).mock(return_value=jpeg_response())
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    results = await asyncio.gather(fetch(client), fetch(client), fetch(client))
    assert [(status, body) for status, _h, body in results] == [(200, JPEG)] * 3
    assert route.call_count == 1


async def test_art_url_change_during_download_caches_under_old_url(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    old = b"\xff\xd8\xff" + b"o" * 100

    def change_url_then_answer(_request: httpx.Request) -> httpx.Response:
        rig.media(ART_2)
        return jpeg_response(old)

    first = respx_mock.get(ART).mock(side_effect=change_url_then_answer)
    second = respx_mock.get(ART_2).mock(return_value=jpeg_response(JPEG))
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)

    await fetch(client)  # the old address was fetched; the result may already have been stale
    status, _h, body = await fetch(client)
    assert (status, body) == (200, JPEG)
    assert (first.call_count, second.call_count) == (1, 1)


class CountingStream(httpx.AsyncByteStream):
    """Stream without Content-Length: 64 KiB per chunk, counts the chunks handed out."""

    def __init__(self, chunks: int) -> None:
        self.chunks = chunks
        self.yielded = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(self.chunks):
            self.yielded += 1
            yield b"x" * 65536


async def test_chunked_download_is_aborted_at_limit(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    stream = CountingStream(chunks=1000)  # 64 MB if nobody stopped it
    respx_mock.get(ART).mock(
        return_value=httpx.Response(200, headers={"Content-Type": "image/png"}, stream=stream)
    )
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    status, _h, raw = await fetch(client)
    assert (status, error_of(raw)["message"]) == (502, "Okładka: za duża")
    assert stream.yielded <= ART_MAX_BYTES // 65536 + 2


async def test_exactly_at_limit_is_served(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(ART).mock(return_value=jpeg_response(b"x" * ART_MAX_BYTES))
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    assert (await fetch(client))[0] == 200


async def test_failed_download_is_not_cached(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(ART).mock(return_value=httpx.Response(503))
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    assert (await fetch(client))[0] == 502
    route.mock(return_value=jpeg_response())
    assert (await fetch(client))[0] == 200


async def test_unsupported_content_type_is_502(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(ART).mock(return_value=jpeg_response(b"<html>sekret</html>", "text/html"))
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    status, _h, raw = await fetch(client)
    assert status == 502
    assert error_of(raw)["message"] == "Okładka: nieobsługiwany typ"
    assert b"sekret" not in raw


async def test_content_type_with_parameters_is_accepted(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(ART).mock(return_value=jpeg_response(JPEG, "Image/JPEG; charset=binary"))
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    status, headers, _body = await fetch(client)
    assert (status, headers["Content-Type"]) == (200, "image/jpeg")


async def test_http_error_message_has_status_and_no_response_body(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(ART).mock(return_value=httpx.Response(404, text="tajna tresc odpowiedzi"))
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    status, _h, raw = await fetch(client)
    assert status == 502
    assert (error_of(raw)["code"], error_of(raw)["message"]) == ("failed", "Okładka: HTTP 404")
    assert b"tajna" not in raw


async def test_network_error_message_has_class_name_only(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(ART).mock(side_effect=httpx.ConnectError("sekret-host-123"))
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    status, _h, raw = await fetch(client)
    assert status == 502
    assert error_of(raw)["message"] == "Okładka: błąd połączenia (ConnectError)"
    assert b"sekret" not in raw


async def test_lock_during_download_does_not_serve_the_cover(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    def lock_then_answer(_request: httpx.Request) -> httpx.Response:
        rig.session("locked")
        return jpeg_response()

    respx_mock.get(ART).mock(side_effect=lock_then_answer)
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    status, _h, raw = await fetch(client)
    assert (status, error_of(raw)["code"]) == (423, "locked")


async def test_requires_token(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    rig.session("active")
    rig.media(ART)
    client = await make_client(aiohttp_client, rig, http)
    async with client.get(PATH) as response:
        assert response.status == 401
    assert respx_mock.calls.call_count == 0


async def test_daemon_serves_cover_from_its_own_client_behind_token(
    private_bus: str, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(ART).mock(return_value=jpeg_response())
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    try:

        def active() -> bool:
            state = daemon.store.get("session")
            return state is not None and state.data is not None and state.data["state"] == "active"

        await wait_until(active, 3)
        daemon.store.publish(
            "media",
            MediaData(
                available=True,
                player="p",
                status="playing",
                title=None,
                artist=None,
                album=None,
                art_url=ART,
            ),
        )
        url = f"http://127.0.0.1:{daemon.server.bound_port}{PATH}"
        async with aiohttp.ClientSession() as http:
            async with http.get(url) as refused:
                assert refused.status == 401
            async with http.get(url, headers=AUTH_APP) as ok:
                assert (ok.status, await ok.read()) == (200, JPEG)
    finally:
        await daemon.stop()
