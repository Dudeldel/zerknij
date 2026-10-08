"""`GET /api/v1/media/art`: okładka bieżącego utworu pobrana przez daemona (plan ekranu, zad. 7).

Ekran (WebAssembly w przeglądarce) nie pobiera okładek sam: adres pochodzi z odtwarzacza, a
CORS i prywatność wymagają pośrednika za tokenem i bramką. Okładka jest tylko przy `active`.
Komunikaty błędów powstają ze stałych (usługa, kod HTTP, klasa wyjątku), bez treści odpowiedzi.
"""

import asyncio
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx
import structlog
from aiohttp import web

from deskstation.api.server import error_response
from deskstation.core.errors import SourceFailure
from deskstation.integrations.http_client import TOTAL_TIMEOUT_S
from deskstation.integrations.http_errors import check_response, transport_failure

log = structlog.get_logger(__name__)

ART_PATH = "/api/v1/media/art"
ART_MAX_BYTES = 2 * 1024 * 1024
ART_TYPES = frozenset({"image/jpeg", "image/png"})
SERVICE = "Okładka"

LOCKED_MESSAGE = "Komputer jest zablokowany"
NO_ART_MESSAGE = "Brak okładki"
TOO_LARGE_MESSAGE = f"{SERVICE}: za duża"
BAD_TYPE_MESSAGE = f"{SERVICE}: nieobsługiwany typ"


class ArtError(Exception):
    """Błąd okładki. `message` to zawsze stała, nigdy fragment odpowiedzi."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _fetchable(url: str) -> bool:
    """Tylko `http` i `https` z hostem (nie `file:`, nie ścieżka bez hosta)."""
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


class MediaArt:
    def __init__(self, http: httpx.AsyncClient, current_url: Callable[[], str | None]) -> None:
        self._http = http
        self._current_url = current_url
        # Ostatnia para (adres, bajty, typ); zmiana adresu zastępuje wpis.
        self._cached: tuple[str, bytes, str] | None = None
        self._lock = asyncio.Lock()

    async def get(self) -> tuple[bytes, str]:
        url = self._current_url()
        if url is None or not _fetchable(url):
            raise ArtError(404, "not_found", NO_ART_MESSAGE)
        async with self._lock:
            # Adres odczytany ponownie pod blokadą: czekający widzi wynik poprzedniego pobrania.
            url = self._current_url()
            if url is None or not _fetchable(url):
                raise ArtError(404, "not_found", NO_ART_MESSAGE)
            if self._cached is not None and self._cached[0] == url:
                return self._cached[1], self._cached[2]
            try:
                async with asyncio.timeout(TOTAL_TIMEOUT_S):
                    body, content_type = await self._download(url)
            except (httpx.RequestError, TimeoutError) as exc:
                raise ArtError(502, "failed", transport_failure(exc, SERVICE).message) from exc
            self._cached = (url, body, content_type)
            return body, content_type

    async def _download(self, url: str) -> tuple[bytes, str]:
        # `identity`: limit rozmiaru liczy bajty z sieci, a kompresja (bomba dekompresji) odpada.
        async with self._http.stream(
            "GET", url, headers={"Accept-Encoding": "identity"}
        ) as response:
            try:
                # Bez treści: check_response loguje `response.text`, a strumienia nie czytamy.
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
    """Trasa dla `build_app(extra_routes=…)`; token sprawdza middleware z `build_app`."""

    def locked() -> web.Response:
        return error_response("locked", LOCKED_MESSAGE, status=423)

    async def handle(_request: web.Request) -> web.StreamResponse:
        if not active():
            return locked()
        try:
            body, content_type = await art.get()
        except ArtError as error:
            return error_response(error.code, error.message, status=error.status)
        # Blokada mogła zajść w trakcie pobierania: bramka w chwili odpowiedzi.
        if not active():
            return locked()
        return web.Response(
            body=body, content_type=content_type, headers={"Cache-Control": "no-store"}
        )

    return [web.get(ART_PATH, handle)]
