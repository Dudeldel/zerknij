"""Token API (spec §5.1, §12): plik 0600, wymagany na każdym endpoincie."""

import hmac
import os
import secrets
import stat
from pathlib import Path

from aiohttp import web
from aiohttp.typedefs import Handler, Middleware

MIN_TOKEN_LENGTH = 32
UNAUTHORIZED_TEXT = "Brak lub niepoprawny token"
# Token aplikacji API dla kodu, który działa przed middleware'ami (np. obsługa `Expect`).
API_TOKEN_KEY = web.AppKey("deskstation_api_token", str)


class TokenFileError(Exception):
    pass


def read_api_token(path: Path) -> str:
    """Czyta token, wymagając trybu 0600.

    Brak pliku to FileNotFoundError (doctor i CLI podpowiadają wtedy pierwsze `run`),
    każdy inny problem z plikiem to TokenFileError.
    """
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise TokenFileError(f"{path} ma uprawnienia {mode:o}; wymagane 600 (chmod 600 {path})")
        token = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise TokenFileError(f"{path}: nie można odczytać tokenu ({exc.strerror})") from exc
    except UnicodeDecodeError as exc:
        raise TokenFileError(f"{path}: token zawiera znaki spoza ASCII") from exc
    if len(token) < MIN_TOKEN_LENGTH:
        raise TokenFileError(f"{path}: token krótszy niż {MIN_TOKEN_LENGTH} znaków")
    return token


def ensure_api_token(path: Path) -> str:
    """Zwraca istniejący token albo tworzy nowy (32 bajty, urlsafe) w pliku 0600."""
    try:
        return read_api_token(path)
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as exc:
        raise TokenFileError(f"{path}: nie można utworzyć pliku tokenu ({exc.strerror})") from exc
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(token + "\n")
    except OSError as exc:
        # Pusty plik zablokowałby każdy następny start („token krótszy…”).
        path.unlink(missing_ok=True)
        raise TokenFileError(f"{path}: nie można zapisać tokenu ({exc.strerror})") from exc
    return token


def request_token(request: web.Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header.removeprefix("Bearer ").strip()
    return request.query.get("token")


def token_matches(given: str | None, expected: str) -> bool:
    # Token jest urlsafe, więc ASCII. Tekst spoza ASCII (np. surogaty, którymi aiohttp oddaje
    # bajty spoza UTF-8 z nagłówka) nie pasuje, zamiast rzucić UnicodeEncodeError (HTTP 500).
    return (
        given is not None
        and given.isascii()
        and hmac.compare_digest(given.encode(), expected.encode())
    )


def request_authorized(request: web.Request) -> bool:
    """Ta sama reguła co `auth_middleware`, z tokenem z `request.app[API_TOKEN_KEY]`."""
    return token_matches(request_token(request), request.app[API_TOKEN_KEY])


def auth_middleware(expected: str) -> Middleware:
    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        if not token_matches(request_token(request), expected):
            raise web.HTTPUnauthorized(text=UNAUTHORIZED_TEXT)
        return await handler(request)

    return middleware
