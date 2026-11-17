"""The settings panel's static files: manifest, security headers, CSP hash (plan S9)."""

import base64
import hashlib
import re
from collections.abc import AsyncIterator
from pathlib import Path

import aiohttp
import pytest
from structlog.testing import capture_logs
from yarl import URL

from tests.helpers.clock import FakeClock
from tests.settings.test_access import PL, Panel, start_panel
from zerknij.core.i18n import Texts
from zerknij.settings.access import cookie_name
from zerknij.settings.static import import_map_of, load_panel_files, settings_ui_dir

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


UI_DIR = Path(str(settings_ui_dir()))
EXPECTED_CSP = (
    "default-src 'none'; script-src 'self' 'sha256-{hash}'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
FIXED_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def import_map_hash() -> str:
    text = (UI_DIR / "index.html").read_text(encoding="utf-8")
    match = re.search(r'<script type="importmap">(.*?)</script>', text, re.DOTALL)
    assert match is not None
    return base64.b64encode(hashlib.sha256(match[1].encode("utf-8")).digest()).decode()


@pytest.fixture
async def panel(tmp_path: Path) -> AsyncIterator[Panel]:
    clock = FakeClock()
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as http:
        with capture_logs():
            daemon = await start_panel(tmp_path, clock)
            try:
                yield Panel(daemon, clock, http)
            finally:
                await daemon.stop()


def assert_panel_headers(headers: object) -> None:
    assert isinstance(headers, aiohttp.typedefs.CIMultiDictProxy)
    assert headers["Content-Security-Policy"] == EXPECTED_CSP.format(hash=import_map_hash())
    for name, value in FIXED_HEADERS.items():
        assert headers.getall(name) == [value], name


async def test_index_served_with_csp_and_headers(panel: Panel) -> None:
    cookie = await panel.cookie()
    for path in ("/settings/", "/settings/index.html"):
        reply = await panel.request("GET", path, cookie=cookie)
        assert reply.status == 200
        assert reply.headers["Content-Type"] == "text/html; charset=utf-8"
        assert_panel_headers(reply.headers)
        assert f"<title>{PL['panel.title']}</title>" in reply.text
        assert '<html lang="pl">' in reply.text
        assert "%PANEL_" not in reply.text
    for path, content_type in (
        ("/settings/app.js", "text/javascript"),
        ("/settings/lib/i18n.js", "text/javascript"),
        ("/settings/vendor/preact.module.js", "text/javascript"),
        ("/settings/style.css", "text/css"),
        ("/settings/favicon.svg", "image/svg+xml"),
    ):
        reply = await panel.request("GET", path, cookie=cookie)
        assert reply.status == 200, path
        assert reply.headers["Content-Type"] == f"{content_type}; charset=utf-8"
        assert_panel_headers(reply.headers)
        assert reply.text == (UI_DIR / path.removeprefix("/settings/")).read_text("utf-8")


async def test_every_panel_response_has_the_headers(panel: Panel) -> None:
    code = await panel.code()
    replies = [
        await panel.login(code),
        await panel.login(code),
        await panel.request("GET", "/settings/"),
        await panel.request("GET", "/settings/", headers={"Host": "evil.example"}),
        await panel.request("GET", "/api/v1/settings/x"),
        await panel.request("GET", "/settings/nope.js", cookie=await panel.cookie()),
    ]
    for reply in replies:
        assert_panel_headers(reply.headers)


def test_import_map_hash_in_csp() -> None:
    text = (UI_DIR / "index.html").read_text(encoding="utf-8")
    # The import map is the only inline script; every other script has `src`.
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", text, re.DOTALL)
    inline = [(attrs, body) for attrs, body in scripts if "src=" not in attrs]
    assert len(inline) == 1 and 'type="importmap"' in inline[0][0]
    files = load_panel_files(Texts("pl", PL))
    assert files.import_map_sha256 == import_map_hash()
    assert f"'sha256-{import_map_hash()}'" in files.headers["Content-Security-Policy"]
    assert "'unsafe-inline'" not in files.headers["Content-Security-Policy"]


def test_a_second_inline_script_is_refused() -> None:
    base = '<script type="importmap">{"imports": {}}</script>'
    assert import_map_of(base) == '{"imports": {}}'
    for html in (
        base + "<script>alert(1)</script>",
        base + '<script type="module">x()</script>',
        "<script>alert(1)</script>",
        "",
    ):
        with pytest.raises(ValueError, match="only inline script"):
            import_map_of(html)
    assert import_map_of(base + '<script type="module" src="./app.js"></script>')


async def test_traversal_and_unknown_paths_404(panel: Panel) -> None:
    cookie = await panel.cookie()
    headers = {"Cookie": f"{cookie_name(panel.port)}={cookie}"}
    for raw in (
        "/settings/../settings/package.json",
        "/settings/vendor/../../settings/static.py",
        "/settings/%2e%2e/settings/static.py",
        "/settings/%2E%2E%2Fsettings%2Fstatic.py",
        "/settings/..%2f..%2fapp.py",
        "/settings/vendor/..%2f..%2fapp.py",
        "/settings//etc/passwd",
        "/settings/%2Fetc%2Fpasswd",
        "/settings/" + str(UI_DIR / "index.html").lstrip("/"),
        "/settings/lib/",
        "/settings/vendor",
        "/settings/nope.js",
        "/settings/app.js/",
        "/settings/APP.JS",
        "/settings/.hidden.js",
        "/settings/app.js%00",
    ):
        url = URL(f"http://{panel.own}{raw}", encoded=True)
        async with panel.http.get(url, headers=headers, allow_redirects=False) as response:
            body = await response.text()
            if response.status == 401:
                # Normalized out of `/settings/` by the server: the token API's answer.
                assert body == "Brak lub niepoprawny token", raw
            else:
                assert response.status == 404, raw
                assert response.content_type == "application/json", raw
            assert "import" not in body and "def " not in body, raw


async def test_unserved_files_404(panel: Panel) -> None:
    cookie = await panel.cookie()
    for path in (
        "package.json",
        "LICENSES.md",
        "vendor/LICENSE-preact.txt",
        "vendor/LICENSE-htm.txt",
    ):
        reply = await panel.request("GET", f"/settings/{path}", cookie=cookie)
        assert reply.status == 404, path
        assert reply.json()["error"]["code"] == "not_found"
    files = load_panel_files(Texts("pl", PL)).files
    assert {"index.html", "app.js", "style.css", "lib/i18n.js"} <= files.keys()
    assert {"vendor/preact.module.js", "vendor/hooks.module.js", "vendor/htm.module.js"} <= (
        files.keys()
    )
    assert all(
        Path(name).suffix in {".html", ".js", ".css", ".svg"}
        or (name.startswith("widgets/") and Path(name).suffix in {".jpg", ".json"})
        for name in files
    )


def test_pictures_only_from_the_widgets_directory(tmp_path: Path) -> None:
    root = tmp_path / "ui"
    (root / "widgets" / "deeper").mkdir(parents=True)
    (root / "index.html").write_bytes((UI_DIR / "index.html").read_bytes())
    for name in ("top.jpg", "widgets/ok_1x1.jpg", "widgets/deeper/no.jpg", "widgets/no.png"):
        (root / name).write_bytes(b"\xff\xd8")
    (root / "widgets" / "index.json").write_text("{}", encoding="utf-8")
    (root / "other.json").write_text("{}", encoding="utf-8")
    files = load_panel_files(Texts("pl", PL), root).files
    assert set(files) == {"index.html", "widgets/ok_1x1.jpg", "widgets/index.json"}
    assert files["widgets/ok_1x1.jpg"].content_type == "image/jpeg"
    assert files["widgets/index.json"].content_type == "application/json"


async def test_widget_pictures_served(panel: Panel) -> None:
    cookie = await panel.cookie()
    reply = await panel.request("GET", "/settings/widgets/index.json", cookie=cookie)
    assert reply.status == 200
    assert reply.headers["Content-Type"] == "application/json; charset=utf-8"
    stem = next(iter(reply.json()["images"]))
    headers = {"Cookie": f"{cookie_name(panel.port)}={cookie}"}
    url = f"http://{panel.own}/settings/widgets/{stem}.jpg"
    async with panel.http.get(url, headers=headers) as response:
        assert response.status == 200
        assert response.headers["Content-Type"] == "image/jpeg"
        assert (await response.read()).startswith(b"\xff\xd8")


async def test_static_requires_cookie(panel: Panel) -> None:
    for path in ("/settings/", "/settings/index.html", "/settings/app.js", "/settings/nope"):
        reply = await panel.request("GET", path)
        assert reply.status == 401, path
        assert reply.headers["Content-Type"] == "text/html; charset=utf-8"
        assert PL["panel.session_missing"] in reply.text
        assert "<script" not in reply.text


def test_favicon_is_the_settings_icon_with_a_fixed_colour() -> None:
    favicon = (UI_DIR / "favicon.svg").read_text(encoding="utf-8")
    icon = (UI_DIR / "icons" / "settings.svg").read_text(encoding="utf-8")
    assert favicon == icon.replace('fill="currentColor"', 'fill="#1a66d2"')
    assert "currentColor" not in favicon
