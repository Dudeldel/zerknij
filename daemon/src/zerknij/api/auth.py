"""API token (spec §5.1, §12): a 0600 file, required on every endpoint but the settings panel's.

The settings panel (`zerknij.settings`) authenticates with its own session cookie; its route
handlers are marked with `token_exempt`.
"""

import hmac
import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from aiohttp import web
from aiohttp.typedefs import Handler, Middleware

from zerknij.platform import private_files

MIN_TOKEN_LENGTH = 32
UNAUTHORIZED_TEXT = "Brak lub niepoprawny token"
# API application token for code that runs before the middlewares (e.g. `Expect` handling).
API_TOKEN_KEY = web.AppKey("zerknij_api_token", str)
_TOKEN_EXEMPT_ATTR = "_zerknij_token_exempt"


class TokenFileError(Exception):
    pass


class SecretLabel(NamedTuple):
    """What a secret file holds, in the two Polish cases its error messages need."""

    nominative: str
    genitive: str


TOKEN_LABEL = SecretLabel("token", "tokenu")


def read_api_token(path: Path) -> str:
    """Reads the token, requiring an owner-only file (mode 0600, an owner-only ACL on Windows).

    A missing file is FileNotFoundError (doctor and the CLI then hint at the first `run`), any other
    problem with the file is TokenFileError.
    """
    return _read_secret_file(path, min_length=MIN_TOKEN_LENGTH, label=TOKEN_LABEL)


def _read_secret_file(path: Path, *, min_length: int, label: SecretLabel) -> str:
    try:
        if not private_files.is_private(path):
            raise TokenFileError(
                f"{path} ma uprawnienia {private_files.describe(path)}; "
                f"wymagane {private_files.required()} ({private_files.fix_hint(path)})"
            )
        value = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise TokenFileError(
            f"{path}: nie można odczytać {label.genitive} ({exc.strerror})"
        ) from exc
    except UnicodeDecodeError as exc:
        raise TokenFileError(f"{path}: {label.nominative} zawiera znaki spoza ASCII") from exc
    if len(value) < min_length:
        raise TokenFileError(f"{path}: {label.nominative} krótszy niż {min_length} znaków")
    return value


def ensure_secret_file(
    path: Path, *, new_value: Callable[[], str], min_length: int, label: SecretLabel
) -> str:
    """Returns the value of an existing owner-only secret file, or creates it with `new_value()`.

    The rules are the API token's (`read_api_token`): owner-only (mode 0600, an owner-only ACL on
    Windows), ASCII, at least `min_length` characters; a new file is created exclusively, in a 0700
    directory, and restricted before the value is written. Messages name the file's content by
    `label`.
    """
    try:
        return _read_secret_file(path, min_length=min_length, label=label)
    except FileNotFoundError:
        pass
    value = new_value()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as exc:
        raise TokenFileError(
            f"{path}: nie można utworzyć pliku {label.genitive} ({exc.strerror})"
        ) from exc
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            private_files.restrict(path)  # before the value is written
            handle.write(value + "\n")
    except OSError as exc:
        # An empty file would block every following start ("token shorter…").
        path.unlink(missing_ok=True)
        raise TokenFileError(
            f"{path}: nie można zapisać {label.genitive} ({exc.strerror})"
        ) from exc
    return value


def ensure_api_token(path: Path) -> str:
    """Returns the existing token or creates a new one (32 bytes, urlsafe) in an owner-only file."""
    return ensure_secret_file(
        path,
        new_value=lambda: secrets.token_urlsafe(32),
        min_length=MIN_TOKEN_LENGTH,
        label=TOKEN_LABEL,
    )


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


def token_exempt(handler: Handler) -> Handler:
    """Marks a route handler that checks access itself (the settings panel's `SettingsGuard`).

    `auth_middleware` lets requests routed to such a handler through without the token. The mark
    is on the matched route, not on a path prefix: a request that matches no route still needs the
    token.
    """
    setattr(handler, _TOKEN_EXEMPT_ATTR, True)
    return handler


def is_token_exempt(handler: object) -> bool:
    return getattr(handler, _TOKEN_EXEMPT_ATTR, False) is True


def auth_middleware(expected: str) -> Middleware:
    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        if is_token_exempt(request.match_info.handler):
            return await handler(request)
        if not token_matches(request_token(request), expected):
            raise web.HTTPUnauthorized(text=UNAUTHORIZED_TEXT)
        return await handler(request)

    return middleware
