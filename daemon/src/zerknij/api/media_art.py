"""`GET /api/v1/media/art`: cover art of the current track fetched by the daemon (display plan, task
7).

The display (WebAssembly in the browser) does not fetch cover art itself: the address comes from the
player, and CORS and privacy require an intermediary behind the token and the gate. The cover art is
present only under `active`. Error messages are built from constants (service, HTTP code, exception
class), without the response content.
"""

import asyncio
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import httpx
import structlog
from aiohttp import web

from zerknij.api.server import error_response
from zerknij.core.errors import SourceFailure
from zerknij.core.http import TOTAL_TIMEOUT_S
from zerknij.core.http_errors import check_response, transport_failure
from zerknij.platform.media import LOCAL_ART_PREFIX, MediaError

log = structlog.get_logger(__name__)

ART_PATH = "/api/v1/media/art"
ART_MAX_BYTES = 2 * 1024 * 1024
ART_TYPES = frozenset({"image/jpeg", "image/png"})
SERVICE = "Okładka"

LOCKED_MESSAGE = "Komputer jest zablokowany"
NO_ART_MESSAGE = "Brak okładki"
TOO_LARGE_MESSAGE = f"{SERVICE}: za duża"
BAD_TYPE_MESSAGE = f"{SERVICE}: nieobsługiwany typ"
UNAVAILABLE_MESSAGE = f"{SERVICE}: niedostępna"


class ArtError(Exception):
    """Cover-art error. `message` is always a constant, never a fragment of the response."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _fetchable(url: str) -> bool:
    """Only `http` and `https` with a host (not `file:`, not a path without a host)."""
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


def _local(url: str) -> bool:
    """Art the platform holds (`MediaControl.art`), addressed as `zerknij-art:<id>`."""
    return url.startswith(LOCAL_ART_PREFIX)


class MediaArt:
    """Cover art of the current track: fetched over HTTP, or taken from `local_art` for art the
    platform holds (`zerknij-art:<id>`). Without `local_art` such an address gives 404."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        current_url: Callable[[], str | None],
        *,
        local_art: Callable[[str], Awaitable[tuple[bytes, str]]] | None = None,
    ) -> None:
        self._http = http
        self._current_url = current_url
        self._local_art = local_art
        # The last triple (address, bytes, type); a change of address replaces the entry.
        self._cached: tuple[str, bytes, str] | None = None
        self._lock = asyncio.Lock()

    def _servable(self, url: str | None) -> str | None:
        """The address when it can be served: http(s) with a host, or platform art with a
        provider."""
        if url is None:
            return None
        if _local(url):
            return url if self._local_art is not None else None
        return url if _fetchable(url) else None

    async def get(self) -> tuple[bytes, str]:
        url = self._servable(self._current_url())
        if url is None:
            raise ArtError(404, "not_found", NO_ART_MESSAGE)
        async with self._lock:
            # Address read again under the lock: a waiter sees the result of the previous fetch.
            url = self._servable(self._current_url())
            if url is None:
                raise ArtError(404, "not_found", NO_ART_MESSAGE)
            if self._cached is not None and self._cached[0] == url:
                return self._cached[1], self._cached[2]
            if _local(url):
                body, content_type = await self._platform_art(url)
            else:
                try:
                    async with asyncio.timeout(TOTAL_TIMEOUT_S):
                        body, content_type = await self._download(url)
                except (httpx.RequestError, TimeoutError) as exc:
                    raise ArtError(502, "failed", transport_failure(exc, SERVICE).message) from exc
            self._cached = (url, body, content_type)
            return body, content_type

    async def _platform_art(self, url: str) -> tuple[bytes, str]:
        assert self._local_art is not None  # checked by `_servable`
        try:
            async with asyncio.timeout(TOTAL_TIMEOUT_S):
                body, content_type = await self._local_art(url)
        except (MediaError, TimeoutError) as exc:
            # The platform's message may be built from player data; only a constant goes out.
            raise ArtError(502, "failed", UNAVAILABLE_MESSAGE) from exc
        if content_type not in ART_TYPES:
            log.warning("media_art_bad_type", content_type=content_type[:64])
            raise ArtError(502, "failed", BAD_TYPE_MESSAGE)
        if len(body) > ART_MAX_BYTES:
            raise ArtError(502, "failed", TOO_LARGE_MESSAGE)
        return body, content_type

    async def _download(self, url: str) -> tuple[bytes, str]:
        # `identity`: the size limit counts bytes from the network, and compression (a decompression
        # bomb) is excluded.
        async with self._http.stream(
            "GET", url, headers={"Accept-Encoding": "identity"}
        ) as response:
            try:
                # Without content: check_response logs `response.text`, and we do not read the
                # stream.
                check_response(
                    httpx.Response(response.status_code, headers=response.headers), SERVICE
                )
            except SourceFailure as failure:
                raise ArtError(502, "failed", failure.message) from failure
            encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
            if encoding not in ("", "identity"):
                log.warning("media_art_bad_encoding", content_encoding=encoding[:32])
                raise ArtError(502, "failed", BAD_TYPE_MESSAGE)
            content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type not in ART_TYPES:
                log.warning("media_art_bad_type", content_type=content_type[:64])
                raise ArtError(502, "failed", BAD_TYPE_MESSAGE)
            declared = response.headers.get("Content-Length", "")
            if declared.isdigit() and int(declared) > ART_MAX_BYTES:
                raise ArtError(502, "failed", TOO_LARGE_MESSAGE)
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > ART_MAX_BYTES:
                    raise ArtError(502, "failed", TOO_LARGE_MESSAGE)
            return bytes(body), content_type


def media_art_routes(art: MediaArt, active: Callable[[], bool]) -> list[web.RouteDef]:
    """Route for `build_app(extra_routes=…)`; the token is checked by the middleware from
    `build_app`.
    """

    def locked() -> web.Response:
        return error_response("locked", LOCKED_MESSAGE, status=423)

    async def handle(_request: web.Request) -> web.StreamResponse:
        if not active():
            return locked()
        try:
            body, content_type = await art.get()
        except ArtError as error:
            return error_response(error.code, error.message, status=error.status)
        # Locking may have happened during the fetch: gate at response time.
        if not active():
            return locked()
        return web.Response(
            body=body, content_type=content_type, headers={"Cache-Control": "no-store"}
        )

    return [web.get(ART_PATH, handle)]
