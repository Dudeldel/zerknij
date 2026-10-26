"""Access to the settings panel: a one-time login code, a signed session cookie and the guard.

`zerknij settings` (which holds the API token) asks for a code at `POST /api/v1/settings/code`,
and the browser exchanges it at `GET /settings/login?code=…` for the session cookie. The API token
never reaches the browser.

Every other panel request goes through `SettingsGuard` (plan, note 7): the connection must arrive
on 127.0.0.1 with `Host: 127.0.0.1:<port>` (DNS rebinding), any `Origin` must be
`http://127.0.0.1:<port>` and a request other than GET or HEAD must carry it, a `Sec-Fetch-Site`
must be `same-origin` or `none` (except on the login), and the session cookie must be valid.
A request to the settings API (`/api/v1/settings/*`) also needs `X-Zerknij-Session`, a value bound
to the cookie's session that never travels in a cookie: browsers send cookies to every port on
127.0.0.1, so another local listener could obtain the cookie. The login page hands the value to
the panel in the URL fragment of its refresh (`/settings/#s=<value>`); the panel keeps it in
`sessionStorage`, which is per origin, so per port.
`<port>` is the request's local port, so the rule holds with `api.listen` on `127.0.0.1:<port>`
and on `0.0.0.0:<port>`.

Two guarded routes take no cookie: the login (it sets one) and the OAuth callback of a wizard
(`oauth_callback_route`), which a provider reaches by a cross-site redirect that carries no
`SameSite=Strict` cookie; the wizard engine authorizes it by its single-use OAuth `state`.

Codes expire by `clock.monotonic()`. A cookie carries its expiry as Unix seconds from
`clock.now()`, so it stays valid across daemon restarts (the key is in the state directory).
"""

import base64
import hashlib
import hmac
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from html import escape
from pathlib import Path

from aiohttp import web
from aiohttp.typedefs import Handler
from multidict import MultiMapping

from zerknij.api.auth import SecretLabel, ensure_secret_file, token_exempt
from zerknij.api.server import error_response
from zerknij.core.clock import Clock
from zerknij.core.i18n import Message, Texts

__all__ = [
    "CODE_PATH",
    "CODE_TTL_S",
    "KEY_FILE_NAME",
    "LOGIN_PATH",
    "MAX_CODES",
    "OAUTH_CALLBACK_PATH",
    "PANEL_HOST",
    "PANEL_UNAVAILABLE_MESSAGE",
    "SESSION_HEADER",
    "SESSION_KEY",
    "SESSION_TTL_S",
    "LoginCodes",
    "SessionCookies",
    "SettingsGuard",
    "access_routes",
    "cookie_name",
    "load_cookie_key",
    "local_port",
    "oauth_callback_route",
    "panel_available",
    "render_page",
]

CODE_TTL_S = 60
MAX_CODES = 8
SESSION_TTL_S = 12 * 3600
KEY_FILE_NAME = "settings-cookie.key"
KEY_MIN_LENGTH = 32
KEY_LABEL = SecretLabel("klucz", "klucza")

PANEL_HOST = "127.0.0.1"
# `api.listen` hosts on which the panel is reachable at http://127.0.0.1:<port> (plan, note 17).
PANEL_LISTEN_HOSTS = frozenset({"127.0.0.1", "0.0.0.0"})
PANEL_UNAVAILABLE_MESSAGE = "Panel ustawień wymaga api.listen na 127.0.0.1 albo 0.0.0.0"

CODE_PATH = "/api/v1/settings/code"
LOGIN_PATH = "/settings/login"
PANEL_PATH = "/settings/"
# Where an OAuth provider sends the browser back to (a wizard's `oauth` step, `settings/wizard.py`).
OAUTH_CALLBACK_PATH = "/settings/oauth/callback"
# The panel's URL fragment parameter and request header with the session value (`header_value`).
SESSION_FRAGMENT = "s"
SESSION_HEADER = "X-Zerknij-Session"

BAD_HOST_MESSAGE = "Panel ustawień działa tylko pod adresem http://127.0.0.1"
BAD_ORIGIN_MESSAGE = "Niedozwolone pochodzenie żądania (Origin)"
# Methods a browser sends without `Origin` on a same-origin request (Fetch standard).
SAFE_METHODS = frozenset({"GET", "HEAD"})
# `Sec-Fetch-Site` values of requests the panel itself makes, or the user does by hand.
OWN_FETCH_SITES = frozenset({"same-origin", "none"})

# The session id of a request that passed the guard with a cookie.
SESSION_KEY = web.RequestKey("zerknij_settings_session", str)

_CODE_MAX_LENGTH = 128
_COOKIE_VALUE = re.compile(r"([A-Za-z0-9_-]{22})\.([1-9][0-9]{0,11})\.([0-9a-f]{64})", re.ASCII)


def cookie_name(port: int) -> str:
    """Cookies do not tell ports apart, so instances on other ports use other names."""
    return f"zerknij_settings_{port}"


def panel_available(listen_host: str) -> bool:
    return listen_host in PANEL_LISTEN_HOSTS


def load_cookie_key(state_dir: Path) -> bytes:
    """The cookie signing key from `state_dir` (created on first use, 0600); TokenFileError."""
    value = ensure_secret_file(
        state_dir / KEY_FILE_NAME,
        new_value=lambda: secrets.token_urlsafe(32),
        min_length=KEY_MIN_LENGTH,
        label=KEY_LABEL,
    )
    return value.encode("ascii")


class LoginCodes:
    """One-time login codes: single use, valid `CODE_TTL_S`, at most `MAX_CODES` (oldest dropped).

    Codes are kept by their SHA-256, so looking one up says nothing about the stored ones.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._expiry: dict[bytes, float] = {}  # insertion order: oldest first

    def issue(self) -> str:
        self._purge()
        while len(self._expiry) >= MAX_CODES:
            del self._expiry[next(iter(self._expiry))]
        code = secrets.token_urlsafe(32)
        self._expiry[_digest(code)] = self._clock.monotonic() + CODE_TTL_S
        return code

    def redeem(self, code: str) -> bool:
        """True once for a valid code; the code is gone afterwards."""
        self._purge()
        if not code.isascii() or len(code) > _CODE_MAX_LENGTH:
            return False
        return self._expiry.pop(_digest(code), None) is not None

    def _purge(self) -> None:
        now = self._clock.monotonic()
        for digest in [d for d, expiry in self._expiry.items() if expiry <= now]:
            del self._expiry[digest]


def _digest(code: str) -> bytes:
    return hashlib.sha256(code.encode("ascii")).digest()


class SessionCookies:
    """Session cookie values `<session id>.<expiry>.<HMAC-SHA256>`, signed with `key`."""

    def __init__(self, key: bytes, clock: Clock) -> None:
        self._key = key
        self._clock = clock

    def issue(self) -> str:
        session_id = secrets.token_urlsafe(16)
        expiry = int(self._clock.now().timestamp()) + SESSION_TTL_S
        return f"{session_id}.{expiry}.{self._mac(session_id, expiry)}"

    def verify(self, value: str) -> str | None:
        """The session id of a valid, unexpired value, or None."""
        match = _COOKIE_VALUE.fullmatch(value)
        if match is None:
            return None
        session_id, expiry_text, mac = match.groups()
        expiry = int(expiry_text)
        if not hmac.compare_digest(self._mac(session_id, expiry), mac):
            return None
        now = self._clock.now().timestamp()
        if not now < expiry <= now + SESSION_TTL_S:
            return None
        return session_id

    def header_value(self, session_id: str) -> str:
        """The `X-Zerknij-Session` value of `session_id`: base64url HMAC, without padding."""
        mac = hmac.new(self._key, f"hdr:{session_id}".encode("ascii"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(mac).rstrip(b"=").decode("ascii")

    def verify_header(self, session_id: str, value: str) -> bool:
        """True when `value` is the header value of `session_id` (constant-time compare)."""
        expected = self.header_value(session_id).encode("ascii")
        return hmac.compare_digest(expected, value.encode("utf-8", "surrogatepass"))

    def _mac(self, session_id: str, expiry: int) -> str:
        message = f"{session_id}.{expiry}".encode("ascii")
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()


def local_port(request: web.Request) -> int | None:
    """The port of a connection that arrived on 127.0.0.1, else None."""
    transport = request.transport
    sockname = transport.get_extra_info("sockname") if transport is not None else None
    if not isinstance(sockname, tuple) or len(sockname) < 2 or sockname[0] != PANEL_HOST:
        return None
    port = sockname[1]
    return port if isinstance(port, int) else None


class SettingsGuard:
    """Host, Origin and session checks of the panel's routes (`protect`).

    `headers` (the panel's security headers) go on every response of a protected route, and
    `texts` gives the server-rendered pages their text. `api` routes also need the session
    header (`SESSION_HEADER`).
    """

    def __init__(
        self, key: bytes, clock: Clock, *, texts: Texts, headers: Mapping[str, str]
    ) -> None:
        self._key = key
        self._clock = clock
        self.texts = texts
        self._headers = dict(headers)
        self._cookies: dict[int, SessionCookies] = {}

    def cookies(self, port: int) -> SessionCookies:
        """The cookies of the instance on `port`, signed with a key derived for that port."""
        cookies = self._cookies.get(port)
        if cookies is None:
            port_key = hmac.new(self._key, f"port:{port}".encode(), hashlib.sha256).digest()
            cookies = self._cookies[port] = SessionCookies(port_key, self._clock)
        return cookies

    def protect(
        self,
        handler: Handler,
        *,
        api: bool = False,
        session: bool = True,
        cross_site: bool = False,
    ) -> Handler:
        """`handler` behind the guard, marked token-exempt; `api` picks JSON over pages.

        `cross_site` lets a request that a browser marks as coming from another site
        (`Sec-Fetch-Site`) through: only the login, which arrives from the `file://` start page.
        """

        async def guarded(request: web.Request) -> web.StreamResponse:
            rejected = self._reject(request, api=api, session=session, cross_site=cross_site)
            response = rejected if rejected is not None else await handler(request)
            response.headers.update(self._headers)
            return response

        return token_exempt(guarded)

    def page(self, message: Message, *, status: int) -> web.Response:
        """A server-rendered panel page with the text of `message`."""
        return web.Response(
            text=render_page(self.texts, message),
            status=status,
            content_type="text/html",
            charset="utf-8",
        )

    def _reject(
        self, request: web.Request, *, api: bool, session: bool, cross_site: bool
    ) -> web.Response | None:
        port = local_port(request)
        own = f"{PANEL_HOST}:{port}"
        if (
            port is None
            or request.headers.getall("Host", []) != [own]
            or not request.raw_path.startswith("/")
        ):
            return error_response("bad_host", BAD_HOST_MESSAGE, status=403)
        origins = request.headers.getall("Origin", [])
        if any(origin != f"http://{own}" for origin in origins) or (
            not origins and request.method not in SAFE_METHODS
        ):
            return error_response("bad_origin", BAD_ORIGIN_MESSAGE, status=403)
        # Defence in depth next to SameSite and Origin: a browser that sends `Sec-Fetch-Site`
        # says where the request comes from.
        sites = request.headers.getall("Sec-Fetch-Site", [])
        if not cross_site and any(site not in OWN_FETCH_SITES for site in sites):
            return error_response("bad_origin", BAD_ORIGIN_MESSAGE, status=403)
        if not session:
            return None
        value = request.cookies.get(cookie_name(port))
        session_id = self.cookies(port).verify(value) if value is not None else None
        if session_id is not None and api:
            headers = request.headers.getall(SESSION_HEADER, [])
            if len(headers) != 1 or not self.cookies(port).verify_header(session_id, headers[0]):
                session_id = None
        if session_id is None:
            if api:
                message = self.texts.render(Message("panel.session_missing"))
                return error_response("unauthorized", message, status=401)
            return self.page(Message("panel.session_missing"), status=401)
        request[SESSION_KEY] = session_id
        return None


def render_page(
    texts: Texts,
    message: Message | None,
    *,
    refresh_to: str | None = None,
    link: tuple[str, Message] | None = None,
) -> str:
    """A minimal page (no scripts, no styles; dark through `color-scheme`) with the panel title and
    the text of `message`.

    With `refresh_to`, the page navigates there at once (`<meta http-equiv="refresh">`) and links
    to it (with the title as its text). `link` (a path and its text) is a link after the text,
    in place of the one to `refresh_to`.
    """
    title = escape(texts.render(Message("panel.title")))
    refresh = ""
    parts = [escape(texts.render(message))] if message is not None else []
    if refresh_to is not None:
        target = escape(refresh_to)
        refresh = f'<meta http-equiv="refresh" content="0; url={target}">'
        if link is None:
            parts.append(f'<a href="{target}">{title}</a>')
    if link is not None:
        href, text = link
        parts.append(f'<a href="{escape(href)}">{escape(texts.render(text))}</a>')
    body = " ".join(parts)
    return (
        "<!doctype html>\n"
        f'<html lang="{escape(texts.language)}">\n'
        '<head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        # Dark as the panel, with no styles of its own.
        '<meta name="color-scheme" content="dark">'
        f"{refresh}<title>{title}</title></head>\n"
        f"<body><main><h1>{title}</h1><p>{body}</p></main></body>\n"
        "</html>\n"
    )


def access_routes(
    guard: SettingsGuard, codes: LoginCodes, *, listen_host: str
) -> list[web.RouteDef]:
    """The code endpoint (API token, not guarded) and the login endpoint (guarded, no cookie)."""

    async def issue_code(_request: web.Request) -> web.StreamResponse:
        if not panel_available(listen_host):
            return error_response("panel_unavailable", PANEL_UNAVAILABLE_MESSAGE, status=409)
        return web.json_response(
            {"code": codes.issue(), "expires_in": CODE_TTL_S},
            headers={"Cache-Control": "no-store"},
        )

    async def login(request: web.Request) -> web.StreamResponse:
        port = local_port(request)
        assert port is not None  # the guard checked it
        if not codes.redeem(request.query.get("code", "")):
            return guard.page(Message("panel.code_invalid"), status=403)
        # Not a 303: the browser arrives here from the `file://` start page, a cross-site
        # navigation, and a redirect would keep the chain cross-site, so Chrome would not send the
        # new `SameSite=Strict` cookie to `/settings/`. A navigation started by this page is
        # same-site and carries it. Its fragment carries the session header value to the panel
        # (never sent to a server, so it leaves the panel's origin in no request).
        cookies = guard.cookies(port)
        cookie = cookies.issue()
        session_id = cookies.verify(cookie)
        assert session_id is not None
        target = f"{PANEL_PATH}#{SESSION_FRAGMENT}={cookies.header_value(session_id)}"
        response = web.Response(
            text=render_page(guard.texts, None, refresh_to=target),
            content_type="text/html",
            charset="utf-8",
        )
        response.set_cookie(
            cookie_name(port),
            cookie,
            max_age=SESSION_TTL_S,
            path="/",
            httponly=True,
            samesite="Strict",
        )
        return response

    return [
        web.post(CODE_PATH, issue_code),
        web.get(LOGIN_PATH, guard.protect(login, session=False, cross_site=True)),
    ]


def oauth_callback_route(
    guard: SettingsGuard, complete: Callable[[MultiMapping[str]], Awaitable[str | None]]
) -> web.RouteDef:
    """`GET /settings/oauth/callback`: guarded without a cookie (plan, note 8).

    The provider redirects the browser here from its own site, so the `SameSite=Strict` cookie is
    not sent; `complete` (the wizard engine's) authorizes the request by its OAuth `state` and
    returns the owner of the finished step, or None. The answer is a page without scripts that
    navigates back to the owner's wizard (a same-site navigation, which carries the cookie), or a
    400 page saying the sign-in has expired.
    """

    async def callback(request: web.Request) -> web.StreamResponse:
        owner = await complete(request.query)
        back = Message("wizard.back_to_panel")
        if owner is None:
            text = render_page(
                guard.texts, Message("wizard.oauth_expired"), link=(PANEL_PATH, back)
            )
            return web.Response(text=text, status=400, content_type="text/html", charset="utf-8")
        target = f"{PANEL_PATH}#/setup/{owner}"
        text = render_page(guard.texts, None, refresh_to=target, link=(target, back))
        return web.Response(text=text, content_type="text/html", charset="utf-8")

    # No HEAD: it would run `finish` and use the state up without a page to show.
    return web.get(
        OAUTH_CALLBACK_PATH,
        guard.protect(callback, session=False, cross_site=True),
        allow_head=False,
    )
