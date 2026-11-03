"""`doctor`: the `rozszerzenie …` items from the daemon's `health.extensions`."""

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from aiohttp import web
from pytest_aiohttp import AiohttpServer

from tests.helpers.checks import stub_check
from tests.helpers.doctor_lines import lines, names
from tests.test_app import FAKE_CCUSAGE, TOKEN
from zerknij import paths
from zerknij.config import ApiConfig
from zerknij.core.checks import Check
from zerknij.doctor import check_extensions, run_checks
from zerknij.modules.claude import checks as claude_checks

pytestmark = pytest.mark.linux_only

SINCE = "2026-10-02T10:15:00+00:00"  # in Europe/Warsaw (CEST): 12:15


def health_body(extensions: dict[str, Any], *, status: str = "ok") -> dict[str, Any]:
    return {
        "topics": {
            "session": {"status": "ok", "data": {"state": "active"}},
            "health": {
                "status": status,
                "data": {
                    "session_detection": {"logind": "ok", "gnome": "ok"},
                    "extensions": extensions,
                },
            },
        }
    }


async def serve(aiohttp_server: AiohttpServer, handler: Any) -> ApiConfig:
    app = web.Application()
    app.router.add_get("/api/v1/state", handler)
    server = await aiohttp_server(app)
    return ApiConfig(listen=f"127.0.0.1:{server.port}")


async def serve_json(
    aiohttp_server: AiohttpServer, body: Any, *, http_status: int = 200
) -> ApiConfig:
    async def state(_request: web.Request) -> web.Response:
        return web.json_response(body, status=http_status)

    return await serve(aiohttp_server, state)


async def test_check_extensions_lists_connected_and_disconnected_alphabetically(
    aiohttp_server: AiohttpServer,
) -> None:
    body = health_body(
        {
            "thunderbird": {"connected": False, "version": "0.2.0", "since": SINCE},
            "chrome": {"connected": True, "version": "0.1.0", "since": SINCE},
        }
    )
    api = await serve_json(aiohttp_server, body)
    assert lines(await check_extensions(api, TOKEN)) == [
        "✔ rozszerzenie chrome: połączone, wersja 0.1.0",
        "✘ rozszerzenie thunderbird: niepołączone od 2026-10-02 12:15; kreator w ustawieniach (zerknij settings)",
    ]


async def test_check_extensions_sends_token(aiohttp_server: AiohttpServer) -> None:
    seen: list[str] = []

    async def state(request: web.Request) -> web.Response:
        seen.append(request.headers.get("Authorization", ""))
        return web.json_response(health_body({}))

    api = await serve(aiohttp_server, state)
    assert await check_extensions(api, TOKEN) == []
    assert seen == [f"Bearer {TOKEN}"]


@pytest.mark.parametrize(
    "body",
    [
        health_body({}),
        health_body(
            {"chrome": {"connected": True, "version": "1", "since": SINCE}}, status="stale"
        ),
        {"topics": []},
        [1, 2],
    ],
    ids=["empty", "stale", "foreign", "not-object"],
)
async def test_check_extensions_is_empty_without_usable_health(
    aiohttp_server: AiohttpServer, body: Any
) -> None:
    assert await check_extensions(await serve_json(aiohttp_server, body), TOKEN) == []


async def test_check_extensions_is_empty_on_http_error(aiohttp_server: AiohttpServer) -> None:
    api = await serve_json(aiohttp_server, health_body({}), http_status=500)
    assert await check_extensions(api, TOKEN) == []


async def test_check_extensions_is_empty_on_bad_json(aiohttp_server: AiohttpServer) -> None:
    async def state(_request: web.Request) -> web.Response:
        return web.Response(text="{", content_type="application/json")

    assert await check_extensions(await serve(aiohttp_server, state), TOKEN) == []


async def test_check_extensions_is_empty_without_server() -> None:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    assert await check_extensions(ApiConfig(listen=f"127.0.0.1:{port}"), TOKEN) == []


async def test_run_checks_lists_extensions_right_after_daemon_api(
    aiohttp_server: AiohttpServer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    body = health_body({"chrome": {"connected": True, "version": "0.1.0", "since": SINCE}})
    api = await serve_json(aiohttp_server, body)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    ccusage = tmp_path / "ccusage-fake"
    ccusage.write_text(FAKE_CCUSAGE)
    ccusage.chmod(0o700)
    config = {"api": {"listen": api.listen}, "claude": {"ccusage_command": [str(ccusage)]}}
    (config_dir / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/nonexistent/ds-system")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent/ds-session")
    monkeypatch.setattr(shutil, "which", lambda name: None)

    async def no_usage(_config: Any, **_: Any) -> Check:
        return stub_check("claude: limity", True, "fake")

    monkeypatch.setattr(claude_checks, "check_claude_usage", no_usage)
    paths.api_token_file().write_text(TOKEN, encoding="utf-8")
    paths.api_token_file().chmod(0o600)
    found = names(await run_checks())
    daemon_at = found.index("API daemona")
    assert found[daemon_at : daemon_at + 2] == ["API daemona", "rozszerzenie chrome"]
