"""API token (spec §5.1, §12): a 0600 file, required on every endpoint."""

import hmac
import os
import secrets
from pathlib import Path

from aiohttp import web
from aiohttp.typedefs import Handler, Middleware

from zerknij.platform import private_files

MIN_TOKEN_LENGTH = 32
UNAUTHORIZED_TEXT = "Brak lub niepoprawny token"
# API application token for code that runs before the middlewares (e.g. `Expect` handling).
API_TOKEN_KEY = web.AppKey("zerknij_api_token", str)


class TokenFileError(Exception):
    pass


def read_api_token(path: Path) -> str:
    """Reads the token, requiring an owner-only file (mode 0600, an owner-only ACL on Windows).

    A missing file is FileNotFoundError (doctor and the CLI then hint at the first `run`), any other
    problem with the file is TokenFileError.
    """
    try:
        if not private_files.is_private(path):
            raise TokenFileError(
                f"{path} ma uprawnienia {private_files.describe(path)}; "
                f"wymagane {private_files.required()} ({private_files.fix_hint(path)})"
            )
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
    """Returns the existing token or creates a new one (32 bytes, urlsafe) in an owner-only file."""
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
            private_files.restrict(path)  # before the token is written
            handle.write(token + "\n")
    except OSError as exc:
        # An empty file would block every following start ("token shorter…").
        path.unlink(missing_ok=True)
        raise TokenFileError(f"{path}: nie można zapisać tokenu ({exc.strerror})") from exc
    return token


def request_token(request: web.Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header.removeprefix("Bearer ").strip()
    return request.query.get("token")


def token_matches(given: str | None, expected: str) -> bool:
    # The token is urlsafe, so ASCII. Non-ASCII text (e.g. the surrogates aiohttp uses to pass
    # non-UTF-8 header bytes) does not match, instead of raising UnicodeEncodeError (HTTP 500).
    return (
        given is not None
        and given.isascii()
        and hmac.compare_digest(given.encode(), expected.encode())
    )


def request_authorized(request: web.Request) -> bool:
    """The same rule as `auth_middleware`, with the token from `request.app[API_TOKEN_KEY]`."""
    return token_matches(request_token(request), request.app[API_TOKEN_KEY])


def auth_middleware(expected: str) -> Middleware:
    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        if not token_matches(request_token(request), expected):
            raise web.HTTPUnauthorized(text=UNAUTHORIZED_TEXT)
        return await handler(request)

    return middleware
