"""Settings panel access: login code, session cookie, Host and Origin (plan S9, note 7)."""

import asyncio
import errno
import re
import stat
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from structlog.testing import capture_logs

from tests.helpers.clock import FakeClock
from tests.test_app import NO_BUS, TOKEN, make_daemon
from zerknij.app import Daemon
from zerknij.config import UiConfig
from zerknij.i18n import core_catalog
from zerknij.settings.access import (
    CODE_TTL_S,
    KEY_FILE_NAME,
    MAX_CODES,
    SESSION_HEADER,
    SESSION_TTL_S,
    LoginCodes,
    SessionCookies,
    cookie_name,
)

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


PL = core_catalog("pl")
EN = core_catalog("en")
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@dataclass
class Reply:
    status: int
    headers: Mapping[str, str]
    raw_headers: list[tuple[str, str]]
    text: str

    def json(self) -> Any:
        import json

        return json.loads(self.text)


@dataclass
class Panel:
    daemon: Daemon
    clock: FakeClock
    http: aiohttp.ClientSession

    @property
    def port(self) -> int:
        return self.daemon.server.bound_port

    @property
    def own(self) -> str:
        return f"127.0.0.1:{self.port}"

    @property
    def origin(self) -> str:
        return f"http://{self.own}"

    async def request(
        self,
        method: str,
        path: str,
        *,
        cookie: str | None = None,
        cookie_port: int | None = None,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
    ) -> Reply:
        sent = dict(headers or {})
        if cookie is not None:
            sent["Cookie"] = f"{cookie_name(cookie_port or self.port)}={cookie}"
        url = f"http://{self.own}{path}"
        async with self.http.request(
            method, url, headers=sent, data=body, allow_redirects=False
        ) as response:
            raw = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in response.raw_headers]
            return Reply(response.status, response.headers, raw, await response.text())

    async def code(self) -> str:
        reply = await self.request("POST", "/api/v1/settings/code", headers=AUTH)
        assert reply.status == 200, reply.text
        body = reply.json()
        assert body["expires_in"] == CODE_TTL_S
        code: str = body["code"]
        return code

    async def login(self, code: str) -> Reply:
        return await self.request("GET", f"/settings/login?code={code}")

    async def cookie(self) -> str:
        return (await self.session())[0]

    async def session(self) -> tuple[str, dict[str, str]]:
        """A logged-in session: the cookie and the session header the panel sends with it."""
        reply = await self.login(await self.code())
        assert reply.status == 200, reply.text
        return set_cookie(reply, self.port)["value"], {SESSION_HEADER: fragment_value(reply)}


_REFRESH = re.compile(r'<meta http-equiv="refresh" content="0; url=/settings/#s=([A-Za-z0-9_-]+)">')


def fragment_value(reply: Reply) -> str:
    """The session header value in the fragment of the login page's refresh."""
    match = _REFRESH.search(reply.text)
    assert match is not None, reply.text
    return match.group(1)


def set_cookie(reply: Reply, port: int) -> dict[str, str]:
    """The panel cookie set by `reply`: its value and attributes (lowercased names)."""
    headers = [value for name, value in reply.raw_headers if name.lower() == "set-cookie"]
    assert len(headers) == 1, headers
    parsed: SimpleCookie = SimpleCookie()
    parsed.load(headers[0])
    morsel = parsed[cookie_name(port)]
    attributes = {key: str(value) for key, value in morsel.items() if value}
    return {"value": morsel.value, "raw": headers[0], **attributes}


async def start_panel(
    tmp_path: Path, clock: FakeClock, *, listen: str = "127.0.0.1:0", **sections: Any
) -> Daemon:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / f"state-{listen.replace(':', '_')}.db",
        listen=listen,
        clock=clock,
        state_dir=tmp_path / "state",
        **sections,
    )
    await daemon.start()
    return daemon


@pytest.fixture
async def http() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as session:
        yield session


@pytest.fixture
async def panel(tmp_path: Path, http: aiohttp.ClientSession) -> AsyncIterator[Panel]:
    clock = FakeClock()
    with capture_logs():
        daemon = await start_panel(tmp_path, clock)
        try:
            yield Panel(daemon, clock, http)
        finally:
            await daemon.stop()


# --- login code ---------------------------------------------------------------------------------


async def test_code_requires_api_token(panel: Panel) -> None:
    cookie = await panel.cookie()
    for headers in ({}, {"Authorization": "Bearer " + "x" * 40}):
        reply = await panel.request("POST", "/api/v1/settings/code", headers=headers)
        assert reply.status == 401
    reply = await panel.request(
        "POST", "/api/v1/settings/code", cookie=cookie, headers={"Origin": panel.origin}
    )
    assert reply.status == 401  # the cookie does not stand in for the token
    assert (await panel.request("POST", "/api/v1/settings/code", headers=AUTH)).status == 200


async def test_code_is_single_use(panel: Panel) -> None:
    code = await panel.code()
    assert (await panel.login(code)).status == 200
    again = await panel.login(code)
    assert again.status == 403
    assert PL["panel.code_invalid"] in again.text
    assert not [name for name, _ in again.raw_headers if name.lower() == "set-cookie"]


def test_codes_expire_after_60_s_and_are_single_use() -> None:
    clock = FakeClock()
    codes = LoginCodes(clock)
    early, late = codes.issue(), codes.issue()
    assert early != late
    clock.advance(CODE_TTL_S - 0.5)
    assert codes.redeem(early)
    assert not codes.redeem(early)
    clock.advance(0.5)
    assert not codes.redeem(late)


async def test_code_expires_after_60_s(panel: Panel) -> None:
    fresh = await panel.code()
    panel.clock.advance(CODE_TTL_S - 1)
    assert (await panel.login(fresh)).status == 200
    stale = await panel.code()
    panel.clock.advance(CODE_TTL_S)
    reply = await panel.login(stale)
    assert reply.status == 403
    assert PL["panel.code_invalid"] in reply.text


def test_at_most_max_codes_oldest_dropped() -> None:
    codes = LoginCodes(FakeClock())
    issued = [codes.issue() for _ in range(MAX_CODES + 2)]
    assert not codes.redeem(issued[0])
    assert not codes.redeem(issued[1])
    assert all(codes.redeem(code) for code in issued[2:])


def test_odd_codes_are_rejected() -> None:
    codes = LoginCodes(FakeClock())
    codes.issue()
    for code in ("", "ż" * 43, "a" * 10_000, "\udcff"):
        assert not codes.redeem(code)


async def test_parallel_redeem_succeeds_once(panel: Panel) -> None:
    code = await panel.code()
    replies = await asyncio.gather(*(panel.login(code) for _ in range(8)))
    assert sorted(reply.status for reply in replies) == [200] + [403] * 7


async def test_login_sets_cookie_with_flags(panel: Panel) -> None:
    reply = await panel.login(await panel.code())
    cookie = set_cookie(reply, panel.port)
    assert cookie["httponly"] is not None and "HttpOnly" in cookie["raw"]
    assert cookie["samesite"] == "Strict"
    assert cookie["path"] == "/"
    assert cookie["max-age"] == str(SESSION_TTL_S) == "43200"
    assert "domain" not in cookie
    assert re.fullmatch(r"[A-Za-z0-9_-]{22}\.[0-9]+\.[0-9a-f]{64}", cookie["value"])


async def test_login_redirects_to_settings(panel: Panel) -> None:
    # A page that navigates to /settings/ rather than a 303: the browser comes from the `file://`
    # start page (cross-site), and Chrome does not send a SameSite=Strict cookie on a redirect in
    # that chain. The page's own navigation is same-site and carries it.
    reply = await panel.login(await panel.code())
    assert reply.status == 200
    assert reply.headers["Content-Type"] == "text/html; charset=utf-8"
    value = fragment_value(reply)
    assert f'<a href="/settings/#s={value}">' in reply.text
    cookie = set_cookie(reply, panel.port)["value"]
    index = await panel.request("GET", "/settings/", cookie=cookie)
    assert index.status == 200
    assert '<script type="importmap">' in index.text


async def test_invalid_code_page(panel: Panel) -> None:
    await panel.code()
    for query in ("?code=" + "A" * 43, "?code=", "", "?code=%FF%FE", "?code=" + "a" * 5000):
        reply = await panel.request("GET", f"/settings/login{query}")
        assert reply.status == 403, query
        assert reply.headers["Content-Type"] == "text/html; charset=utf-8"
        assert PL["panel.code_invalid"] in reply.text
        assert f"<title>{PL['panel.title']}</title>" in reply.text
        assert not [name for name, _ in reply.raw_headers if name.lower() == "set-cookie"]


# --- session cookie -----------------------------------------------------------------------------


async def test_cookie_survives_restart(tmp_path: Path, http: aiohttp.ClientSession) -> None:
    clock = FakeClock()
    with capture_logs():
        first = await start_panel(tmp_path, clock)
        port = first.server.bound_port
        try:
            cookie = await Panel(first, clock, http).cookie()
        finally:
            await first.stop()
        second = await start_panel(tmp_path, clock, listen=f"127.0.0.1:{port}")
        try:
            panel = Panel(second, clock, http)
            assert (await panel.request("GET", "/settings/", cookie=cookie)).status == 200
        finally:
            await second.stop()


async def test_cookie_expires_after_12_h(panel: Panel) -> None:
    cookie = await panel.cookie()
    panel.clock.advance(SESSION_TTL_S - 1)
    assert (await panel.request("GET", "/settings/", cookie=cookie)).status == 200
    panel.clock.advance(1)
    reply = await panel.request("GET", "/settings/", cookie=cookie)
    assert reply.status == 401
    assert PL["panel.session_missing"] in reply.text


def test_session_cookies_reject_forgeries() -> None:
    clock = FakeClock()
    cookies = SessionCookies(b"k" * 32, clock)
    value = cookies.issue()
    session_id, expiry, mac = value.split(".")
    assert cookies.verify(value) == session_id
    flipped = mac[:-1] + ("0" if mac[-1] != "0" else "1")
    forged = [
        f"{session_id}.{expiry}.{flipped}",
        f"{session_id}.{int(expiry) + 3600}.{mac}",
        f"{'A' * 22}.{expiry}.{mac}",
        SessionCookies(b"o" * 32, clock).issue(),
        f"{value}.",
        f" {value}",
        value.upper(),
        "",
        "ż" * 90,
    ]
    assert [cookies.verify(item) for item in forged] == [None] * len(forged)


def test_session_cookie_with_far_expiry_is_rejected() -> None:
    clock = FakeClock()
    cookies = SessionCookies(b"k" * 32, clock)
    later = FakeClock()
    later.advance(3600)
    issued_later = SessionCookies(b"k" * 32, later).issue()
    assert cookies.verify(issued_later) is None  # expiry beyond now + 12 h


async def test_tampered_cookie_rejected(panel: Panel) -> None:
    cookie = await panel.cookie()
    session_id, expiry, mac = cookie.split(".")
    flipped = mac[:-1] + ("0" if mac[-1] != "0" else "1")
    for value in (
        f"{session_id}.{expiry}.{flipped}",
        f"{session_id}.{int(expiry) + 60}.{mac}",
        f"{'B' * 22}.{expiry}.{mac}",
        SessionCookies(b"z" * 43, panel.clock).issue(),
        "garbage",
    ):
        for path in ("/settings/", "/api/v1/settings/x"):
            reply = await panel.request("GET", path, cookie=value)
            assert reply.status == 401, (value, path)


async def test_cookie_of_another_port_rejected(tmp_path: Path, http: aiohttp.ClientSession) -> None:
    clock = FakeClock()
    with capture_logs():
        first = await start_panel(tmp_path, clock)
        second = await start_panel(tmp_path, clock, listen="127.0.0.1:0")
        try:
            a, b = Panel(first, clock, http), Panel(second, clock, http)
            assert a.port != b.port
            cookie = await a.cookie()
            assert (await a.request("GET", "/settings/", cookie=cookie)).status == 200
            # Under its own name (cookies do not tell ports apart) and renamed for the other port.
            for cookie_port in (a.port, b.port):
                reply = await b.request("GET", "/settings/", cookie=cookie, cookie_port=cookie_port)
                assert reply.status == 401, cookie_port
        finally:
            await second.stop()
            await first.stop()


# --- API, Origin and Host -----------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/v1/settings/config", "/api/v1/settings/status"])
async def test_api_requires_cookie(panel: Panel, path: str) -> None:
    for method in ("GET", "POST", "PUT"):
        reply = await panel.request(method, path, headers={"Origin": panel.origin})
        assert reply.status == 401, method
        body = reply.json()
        assert body["ok"] is False
        assert body["error"]["code"] == "unauthorized"
        assert body["error"]["message"] == PL["panel.session_missing"]
    cookie, session = await panel.session()
    reply = await panel.request("GET", "/api/v1/settings/nope", cookie=cookie, headers=session)
    assert reply.status == 404
    assert reply.json()["error"]["code"] == "not_found"


async def test_api_token_alone_is_rejected(panel: Panel) -> None:
    for path in ("/settings/", "/settings/app.js", "/api/v1/settings/config"):
        for reply in (
            await panel.request("GET", path, headers=AUTH),
            await panel.request("GET", f"{path}?token={TOKEN}"),
        ):
            assert reply.status == 401, path


async def test_cookie_does_not_open_the_token_api(panel: Panel) -> None:
    cookie = await panel.cookie()
    for path in ("/api/v1/state", "/settings", "/ui/"):
        reply = await panel.request("GET", path, cookie=cookie)
        assert reply.status == 401, path
        assert reply.text == "Brak lub niepoprawny token"


@pytest.mark.parametrize(
    ("path", "past_the_guard"),
    [("/api/v1/settings/config", 404), ("/api/v1/settings/status", 200)],
)
async def test_post_without_origin_rejected(panel: Panel, path: str, past_the_guard: int) -> None:
    cookie, session = await panel.session()
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        reply = await panel.request(method, path, cookie=cookie, headers=session)
        assert reply.status == 403, method
        assert reply.json()["error"]["code"] == "bad_origin"
    reply = await panel.request(
        "POST", path, cookie=cookie, headers={"Origin": panel.origin, **session}
    )
    assert reply.status == past_the_guard


async def test_wrong_origin_rejected(panel: Panel) -> None:
    cookie = await panel.cookie()
    wrong = (
        "null",
        "http://evil.example",
        f"http://localhost:{panel.port}",
        f"https://127.0.0.1:{panel.port}",
        f"http://127.0.0.1:{panel.port + 1}",
        f"http://127.0.0.1:{panel.port}/",
        "",
    )
    for origin in wrong:
        for method, path in (
            ("GET", "/settings/"),
            ("GET", "/api/v1/settings/config"),
            ("POST", "/api/v1/settings/config"),
        ):
            reply = await panel.request(method, path, cookie=cookie, headers={"Origin": origin})
            assert reply.status == 403, (origin, method, path)
            assert reply.json()["error"]["code"] == "bad_origin"
    # A second Origin header next to the right one.
    async with panel.http.get(
        f"{panel.origin}/settings/",
        headers=[  # type: ignore[arg-type]
            ("Cookie", f"{cookie_name(panel.port)}={cookie}"),
            ("Origin", panel.origin),
            ("Origin", "http://evil.example"),
        ],
    ) as response:
        assert response.status == 403


async def test_get_without_origin_allowed(panel: Panel) -> None:
    cookie = await panel.cookie()
    for path in ("/settings/", "/settings/app.js"):
        assert (await panel.request("GET", path, cookie=cookie)).status == 200
        reply = await panel.request("GET", path, cookie=cookie, headers={"Origin": panel.origin})
        assert reply.status == 200


async def test_wrong_host_rejected(panel: Panel) -> None:
    code = await panel.code()
    cookie = await panel.cookie()
    hosts = (
        f"localhost:{panel.port}",
        f"evil.example:{panel.port}",
        "127.0.0.1",
        f"127.0.0.1:{panel.port + 1}",
        f"127.0.0.1.:{panel.port}",
        f"[::1]:{panel.port}",
    )
    for host in hosts:
        for path in ("/settings/", "/api/v1/settings/config", f"/settings/login?code={code}"):
            reply = await panel.request("GET", path, cookie=cookie, headers={"Host": host})
            assert reply.status == 403, (host, path)
            assert reply.json()["error"]["code"] == "bad_host"
    # The guard rejected the login before redeeming the code.
    assert (await panel.login(code)).status == 200


async def test_api_token_never_in_settings_responses(panel: Panel) -> None:
    code = await panel.code()
    replies = [
        await panel.request("POST", "/api/v1/settings/code", headers=AUTH),
        await panel.login(code),
        await panel.login(code),
        await panel.request("GET", "/settings/"),
        await panel.request("GET", "/api/v1/settings/x", headers=AUTH),
        await panel.request("GET", "/settings/", headers={"Host": "evil.example"}),
        await panel.request("GET", "/settings/", headers={"Origin": "null"}),
    ]
    cookie = await panel.cookie()
    for path in ("/settings/", "/settings/app.js", "/settings/nope", "/api/v1/settings/x"):
        replies.append(await panel.request("GET", f"{path}?token={TOKEN}", cookie=cookie))
    for reply in replies:
        assert TOKEN not in reply.text
        assert all(TOKEN not in name and TOKEN not in value for name, value in reply.raw_headers)


async def test_key_file_is_0600(panel: Panel, tmp_path: Path) -> None:
    key = tmp_path / "state" / KEY_FILE_NAME
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert len(key.read_text(encoding="ascii").strip()) >= 32


async def test_unreadable_key_file_stops_the_start(tmp_path: Path) -> None:
    from zerknij.app import StartupError

    state = tmp_path / "state"
    state.mkdir()
    (state / KEY_FILE_NAME).write_text("k" * 43, encoding="ascii")
    (state / KEY_FILE_NAME).chmod(0o644)
    with pytest.raises(StartupError, match="600"):
        make_daemon(NO_BUS, None, state_dir=state)


async def test_panel_unavailable_on_other_listen(
    tmp_path: Path, http: aiohttp.ClientSession
) -> None:
    clock = FakeClock()
    with capture_logs():
        daemon = await start_panel(tmp_path, clock, listen="127.0.0.2:0")
        try:
            url = f"http://127.0.0.2:{daemon.server.bound_port}/api/v1/settings/code"
            async with http.post(url, headers=AUTH) as response:
                assert response.status == 409
                body = await response.json()
            assert body["ok"] is False
            assert body["error"]["code"] == "panel_unavailable"
            assert "code" not in body
        finally:
            await daemon.stop()


async def test_pages_follow_ui_language(tmp_path: Path, http: aiohttp.ClientSession) -> None:
    clock = FakeClock()
    with capture_logs():
        daemon = await start_panel(tmp_path, clock, ui=UiConfig(language="en"))
        try:
            panel = Panel(daemon, clock, http)
            missing = await panel.request("GET", "/settings/")
            assert '<html lang="en">' in missing.text
            assert EN["panel.session_missing"] in missing.text
            invalid = await panel.login("nope")
            assert EN["panel.code_invalid"] in invalid.text
            index = await panel.request("GET", "/settings/", cookie=await panel.cookie())
            assert f"<title>{EN['panel.title']}</title>" in index.text
            assert '<html lang="en">' in index.text
        finally:
            await daemon.stop()


def test_cookie_expiry_must_be_canonical() -> None:
    cookies = SessionCookies(b"k" * 32, FakeClock())
    value = cookies.issue()
    session_id, expiry, mac = value.split(".")
    assert cookies.verify(value) == session_id
    # The MAC covers the expiry as a number, so a zero-padded copy must not pass as the same value.
    assert cookies.verify(f"{session_id}.0{expiry}.{mac}") is None
    assert cookies.verify(f"{session_id}.00{expiry}.{mac}") is None
    assert cookies.verify(f"{session_id}.0.{mac}") is None


class StubTransport:
    def __init__(self, sockname: tuple[str, int]) -> None:
        self.sockname = sockname

    def get_extra_info(self, name: str, default: object = None) -> object:
        return self.sockname if name == "sockname" else default

    def is_closing(self) -> bool:
        return False


async def test_zero_listen_serves_only_connections_on_127_0_0_1() -> None:
    from aiohttp.test_utils import make_mocked_request
    from aiohttp.web import Request, Response, StreamResponse

    from zerknij.config import ApiConfig
    from zerknij.core.i18n import Texts
    from zerknij.settings.access import SettingsGuard, panel_available

    port = 8765
    assert panel_available(ApiConfig(listen=f"0.0.0.0:{port}", allow_lan=True).host)
    assert panel_available(ApiConfig(listen=f"127.0.0.1:{port}").host)
    for listen in (f"192.168.1.5:{port}", f"[::1]:{port}", f"localhost:{port}"):
        assert not panel_available(ApiConfig(listen=listen, allow_lan=True).host), listen

    guard = SettingsGuard(b"k" * 32, FakeClock(), texts=Texts("pl", PL), headers={})

    async def ok(_request: Request) -> StreamResponse:
        return Response(text="ok")

    protected = guard.protect(ok)
    cookie = f"{cookie_name(port)}={guard.cookies(port).issue()}"

    async def status(sockname: tuple[str, int], host: str) -> tuple[int, str]:
        request = make_mocked_request(
            "GET",
            "/settings/",
            headers={"Host": host, "Cookie": cookie},
            transport=StubTransport(sockname),  # type: ignore[arg-type]
        )
        response = await protected(request)
        assert isinstance(response, Response)
        return response.status, response.text or ""

    assert await status(("127.0.0.1", port), f"127.0.0.1:{port}") == (200, "ok")
    # A LAN connection to a 0.0.0.0 socket, even with a forged Host.
    for host in (f"127.0.0.1:{port}", f"192.168.1.5:{port}"):
        code, text = await status(("192.168.1.5", port), host)
        assert code == 403 and '"bad_host"' in text, host


async def test_cross_site_fetch_rejected(panel: Panel) -> None:
    cookie = await panel.cookie()
    for site in ("cross-site", "same-site", "bogus", ""):
        for method, path, origin in (
            ("GET", "/settings/", {}),
            ("GET", "/settings/app.js", {}),
            ("GET", "/api/v1/settings/config", {}),
            ("POST", "/api/v1/settings/config", {"Origin": panel.origin}),
        ):
            reply = await panel.request(
                method, path, cookie=cookie, headers={"Sec-Fetch-Site": site, **origin}
            )
            assert reply.status == 403, (site, method, path)
            assert reply.json()["error"]["code"] == "bad_origin"
    for site in ("same-origin", "none"):
        reply = await panel.request(
            "GET", "/settings/", cookie=cookie, headers={"Sec-Fetch-Site": site}
        )
        assert reply.status == 200, site
    # The login comes from the `file://` start page: Chrome marks it cross-site.
    for site in ("cross-site", "none", "same-origin"):
        reply = await panel.request(
            "GET", f"/settings/login?code={await panel.code()}", headers={"Sec-Fetch-Site": site}
        )
        assert reply.status == 200, site


def test_key_file_errors_name_the_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from zerknij.api.auth import TokenFileError
    from zerknij.settings.access import load_cookie_key

    key = tmp_path / KEY_FILE_NAME
    key.write_text("krotki\n", encoding="ascii")
    key.chmod(0o600)
    with pytest.raises(TokenFileError) as short:
        load_cookie_key(tmp_path)
    assert str(short.value) == f"{key}: klucz krótszy niż 32 znaków"
    key.write_bytes("ż".encode() * 40)
    with pytest.raises(TokenFileError) as non_ascii:
        load_cookie_key(tmp_path)
    assert str(non_ascii.value) == f"{key}: klucz zawiera znaki spoza ASCII"
    (tmp_path / "file").write_text("x", encoding="ascii")
    with pytest.raises(TokenFileError) as unreadable:
        load_cookie_key(tmp_path / "file")
    assert str(unreadable.value) == (
        f"{tmp_path / 'file' / KEY_FILE_NAME}: nie można odczytać klucza (Not a directory)"
    )

    def refuse(*args: Any, **kwargs: Any) -> int:
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr("zerknij.api.auth.os.open", refuse)
    with pytest.raises(TokenFileError) as uncreatable:
        load_cookie_key(tmp_path / "new")
    assert str(uncreatable.value) == (
        f"{tmp_path / 'new' / KEY_FILE_NAME}: nie można utworzyć pliku klucza (Permission denied)"
    )


# --- session header -----------------------------------------------------------------------------


async def test_login_page_carries_the_fragment(panel: Panel) -> None:
    reply = await panel.login(await panel.code())
    value = fragment_value(reply)
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", value)  # base64url of an HMAC-SHA256, no padding
    assert value not in set_cookie(reply, panel.port)["raw"]
    assert fragment_value(await panel.login(await panel.code())) != value


def test_session_header_value_is_an_hmac_of_the_session_id() -> None:
    import base64
    import hashlib
    import hmac

    cookies = SessionCookies(b"k" * 32, FakeClock())
    session_id = cookies.verify(cookies.issue())
    assert session_id is not None
    mac = hmac.new(b"k" * 32, f"hdr:{session_id}".encode(), hashlib.sha256).digest()
    value = base64.urlsafe_b64encode(mac).rstrip(b"=").decode()
    assert cookies.header_value(session_id) == value
    assert cookies.verify_header(session_id, value)
    assert not cookies.verify_header(session_id, value[:-1])
    assert not cookies.verify_header(session_id, "\udc80" + value[1:])
    other = ("y" if session_id[0] == "x" else "x") + session_id[1:]
    assert not cookies.verify_header(other, value)
    assert SessionCookies(b"j" * 32, FakeClock()).header_value(session_id) != value


async def test_api_requires_session_header(panel: Panel) -> None:
    cookie, session = await panel.session()
    value = session[SESSION_HEADER]
    other = value[:-1] + ("B" if value.endswith("A") else "A")  # one character off, never equal
    wrong = ({}, {SESSION_HEADER: ""}, {SESSION_HEADER: other})
    for headers in wrong:
        for method in ("GET", "POST", "PUT"):
            reply = await panel.request(
                method,
                "/api/v1/settings/config",
                cookie=cookie,
                headers={"Origin": panel.origin, **headers},
            )
            assert reply.status == 401, (method, headers)
            body = reply.json()
            assert body["error"]["code"] == "unauthorized"
            assert body["error"]["message"] == PL["panel.session_missing"]
    # Twice the right value is not one value.
    async with panel.http.get(
        f"{panel.origin}/api/v1/settings/config",
        headers=[  # type: ignore[arg-type]
            ("Cookie", f"{cookie_name(panel.port)}={cookie}"),
            (SESSION_HEADER, session[SESSION_HEADER]),
            (SESSION_HEADER, session[SESSION_HEADER]),
        ],
    ) as response:
        assert response.status == 401
    # The header without the cookie opens nothing either.
    reply = await panel.request("GET", "/api/v1/settings/config", headers=session)
    assert reply.status == 401
    reply = await panel.request("GET", "/api/v1/settings/config", cookie=cookie, headers=session)
    assert reply.status == 200
    # The code endpoint keeps the API token and needs no session header.
    assert (await panel.request("POST", "/api/v1/settings/code", headers=AUTH)).status == 200


async def test_session_header_is_bound_to_the_session(panel: Panel) -> None:
    first_cookie, first = await panel.session()
    second_cookie, second = await panel.session()
    assert first != second
    for cookie, session in ((first_cookie, second), (second_cookie, first)):
        reply = await panel.request(
            "GET", "/api/v1/settings/config", cookie=cookie, headers=session
        )
        assert reply.status == 401
    for cookie, session in ((first_cookie, first), (second_cookie, second)):
        reply = await panel.request(
            "GET", "/api/v1/settings/config", cookie=cookie, headers=session
        )
        assert reply.status == 200


async def test_static_needs_no_session_header(panel: Panel) -> None:
    cookie = await panel.cookie()
    for path in ("/settings/", "/settings/app.js", "/settings/lib/session.js"):
        reply = await panel.request("GET", path, cookie=cookie)
        assert reply.status == 200, path


async def test_session_header_never_in_cookies(panel: Panel) -> None:
    reply = await panel.login(await panel.code())
    value = fragment_value(reply)
    set_cookies = [v for name, v in reply.raw_headers if name.lower() == "set-cookie"]
    assert set_cookies and all(value not in header for header in set_cookies)
    cookie = set_cookie(reply, panel.port)["value"]
    session = {SESSION_HEADER: value}
    for path in ("/settings/", "/settings/app.js", "/api/v1/settings/config"):
        reply = await panel.request("GET", path, cookie=cookie, headers=session)
        assert all(
            value not in v for name, v in reply.raw_headers if name.lower() == "set-cookie"
        ), path
        assert value not in reply.text, path
