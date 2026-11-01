"""`GET /api/v1/media/art` for art the platform holds (`zerknij-art:<id>`): bytes from
`MediaControl.art` through `MediaArt(local_art=…)`.

Not marked `linux_only`: these tests need neither DBus nor a daemon, so they run on both systems
(the HTTP variant stays in `test_media_art.py`).
"""

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx
from aiohttp.test_utils import TestClient

from tests.helpers.clock import FakeClock
from zerknij.api.clients import ClientHub
from zerknij.api.media_art import (
    ART_MAX_BYTES,
    BAD_TYPE_MESSAGE,
    NO_ART_MESSAGE,
    TOO_LARGE_MESSAGE,
    UNAVAILABLE_MESSAGE,
    MediaArt,
    media_art_routes,
)
from zerknij.api.server import build_app
from zerknij.catalog import full_catalog
from zerknij.core.actions import ActionRegistry
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.http import make_http_client
from zerknij.core.privacy import PrivacyGate
from zerknij.core.store import StateStore
from zerknij.modules.media.source import MediaData
from zerknij.platform.media import LOCAL_ART_PREFIX, MediaError
from zerknij.sources.session_logic import SessionData

TOKEN = "a" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PATH = "/api/v1/media/art"
LOCAL = f"{LOCAL_ART_PREFIX}0123456789abcdef"
LOCAL_2 = f"{LOCAL_ART_PREFIX}fedcba9876543210"
JPEG = b"\xff\xd8\xff" + b"j" * (10 * 1024)

AiohttpClient = Callable[[aiohttp.web.Application], Awaitable[TestClient[Any, Any]]]


@dataclass
class Provider:
    """Stands for `MediaControl.art`: records the ids asked for."""

    result: tuple[bytes, str] = (JPEG, "image/jpeg")
    error: Exception | None = None
    calls: list[str] = field(default_factory=list)

    async def art(self, art_url: str) -> tuple[bytes, str]:
        self.calls.append(art_url)
        if self.error is not None:
            raise self.error
        return self.result


@dataclass
class Rig:
    clock: FakeClock
    store: StateStore
    hub: ClientHub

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
    store.publish("session", SessionData(state="active", since=clock.now()))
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
    aiohttp_client: AiohttpClient,
    rig: Rig,
    http: httpx.AsyncClient,
    provider: Provider | None,
) -> TestClient[Any, Any]:
    art = MediaArt(http, current_url(rig), local_art=None if provider is None else provider.art)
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


async def test_local_art_served_from_platform(
    aiohttp_client: AiohttpClient,
    rig: Rig,
    http: httpx.AsyncClient,
    respx_mock: respx.MockRouter,
) -> None:
    provider = Provider()
    rig.media(LOCAL)
    client = await make_client(aiohttp_client, rig, http, provider)

    status, headers, body = await fetch(client)

    assert (status, body) == (200, JPEG)
    assert headers["Content-Type"] == "image/jpeg"
    assert headers["Cache-Control"] == "no-store"
    assert provider.calls == [LOCAL]
    assert respx_mock.calls.call_count == 0  # nothing went over HTTP


@pytest.mark.parametrize(
    ("result", "message"),
    [
        ((JPEG, "image/gif"), BAD_TYPE_MESSAGE),
        ((JPEG, ""), BAD_TYPE_MESSAGE),
        ((b"x" * (ART_MAX_BYTES + 1), "image/png"), TOO_LARGE_MESSAGE),
    ],
)
async def test_local_art_type_and_size_checked(
    aiohttp_client: AiohttpClient,
    rig: Rig,
    http: httpx.AsyncClient,
    result: tuple[bytes, str],
    message: str,
) -> None:
    rig.media(LOCAL)
    client = await make_client(aiohttp_client, rig, http, Provider(result=result))

    status, _headers, raw = await fetch(client)

    assert status == 502
    assert (error_of(raw)["code"], error_of(raw)["message"]) == ("failed", message)


async def test_local_art_at_the_size_limit_is_served(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient
) -> None:
    body = b"x" * ART_MAX_BYTES
    rig.media(LOCAL)
    client = await make_client(aiohttp_client, rig, http, Provider(result=(body, "image/png")))
    status, headers, got = await fetch(client)
    assert (status, headers["Content-Type"], got) == (200, "image/png", body)


async def test_local_art_error_is_502_constant(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient
) -> None:
    rig.media(LOCAL)
    provider = Provider(error=MediaError("SEKRET tytuł utworu"))
    client = await make_client(aiohttp_client, rig, http, provider)

    status, _headers, raw = await fetch(client)

    assert status == 502
    assert error_of(raw) == {"code": "failed", "message": "Okładka: niedostępna"}
    assert UNAVAILABLE_MESSAGE == "Okładka: niedostępna"
    assert b"SEKRET" not in raw


async def test_local_art_without_provider_is_404(
    aiohttp_client: AiohttpClient,
    rig: Rig,
    http: httpx.AsyncClient,
    respx_mock: respx.MockRouter,
) -> None:
    rig.media(LOCAL)
    client = await make_client(aiohttp_client, rig, http, None)

    status, _headers, raw = await fetch(client)

    assert status == 404
    assert (error_of(raw)["code"], error_of(raw)["message"]) == ("not_found", NO_ART_MESSAGE)
    assert respx_mock.calls.call_count == 0


async def test_local_art_cached_per_url(
    aiohttp_client: AiohttpClient, rig: Rig, http: httpx.AsyncClient
) -> None:
    provider = Provider()
    rig.media(LOCAL)
    client = await make_client(aiohttp_client, rig, http, provider)

    assert (await fetch(client))[2] == JPEG
    assert (await fetch(client))[2] == JPEG
    assert provider.calls == [LOCAL]

    png = b"\x89PNG" + b"p" * 100
    provider.result = (png, "image/png")
    rig.media(LOCAL_2)
    status, headers, body = await fetch(client)
    assert (status, body, headers["Content-Type"]) == (200, png, "image/png")
    assert provider.calls == [LOCAL, LOCAL_2]
