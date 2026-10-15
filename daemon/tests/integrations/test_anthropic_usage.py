"""Anthropic limits client (spec §7.11): `respx`, the real API is never called."""

import asyncio
import io
import logging
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
import structlog

from zerknij.core import http_errors
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.integrations import anthropic_usage
from zerknij.integrations.anthropic_usage import (
    ANTHROPIC_BETA,
    SERVICE,
    USAGE_URL,
    AnthropicUsageClient,
)
from zerknij.logging_setup import HANDLER_NAME, configure_logging, masker

TOKEN = "sk-ant-oat01-SYNTETYCZNY-0000"
MARKER = "ZNACZNIK-TRESCI-7f3a"
BODY = {"five_hour": {"utilization": 12.0, "resets_at": "2026-10-01T15:00:00+00:00"}}


@pytest.fixture(autouse=True)
def clean_masker() -> Iterator[None]:
    """The client does not rely on masking: the token must not reach logs even without `masker`."""
    masker.clear()
    yield
    masker.clear()


def test_constants() -> None:
    assert USAGE_URL == "https://api.anthropic.com/api/oauth/usage"
    assert ANTHROPIC_BETA == "oauth-2025-04-20"
    assert SERVICE == "Anthropic"


async def fetch(token: str = TOKEN) -> Any:
    async with httpx.AsyncClient() as http:
        return await AnthropicUsageClient(http).fetch(token)


async def fetch_failure() -> SourceFailure:
    with pytest.raises(SourceFailure) as info:
        await fetch()
    return info.value


async def test_sends_headers_and_returns_json(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=BODY))
    assert await fetch() == BODY
    assert route.call_count == 1
    request = route.calls.last.request
    assert request.method == "GET"
    assert str(request.url) == USAGE_URL
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["anthropic-beta"] == "oauth-2025-04-20"


async def test_each_fetch_uses_given_token(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=BODY))
    async with httpx.AsyncClient() as http:
        client = AnthropicUsageClient(http)
        await client.fetch(TOKEN)
        await client.fetch("sk-ant-oat01-NOWY-SYNTETYCZNY-1111")
    assert [call.request.headers["Authorization"] for call in route.calls] == [
        f"Bearer {TOKEN}",
        "Bearer sk-ant-oat01-NOWY-SYNTETYCZNY-1111",
    ]


async def test_uses_client_default_timeout_from_foundation(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=BODY))
    async with httpx.AsyncClient() as http:
        original = http.get

        async def spy(*args: Any, **kwargs: Any) -> httpx.Response:
            seen.append(kwargs.get("timeout"))
            return await original(*args, **kwargs)

        monkeypatch.setattr(http, "get", spy)
        await AnthropicUsageClient(http).fetch(TOKEN)
    assert seen == [anthropic_usage.TIMEOUT]


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_errors(respx_mock: respx.MockRouter, status: int) -> None:
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(status, text=MARKER))
    failure = await fetch_failure()
    assert failure.kind == ErrorKind.AUTH
    assert failure.message == f"Anthropic: HTTP {status}"


async def test_rate_limit_with_retry_after(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(USAGE_URL).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "120"}, text=MARKER)
    )
    failure = await fetch_failure()
    assert failure.kind == ErrorKind.RATE_LIMIT
    assert failure.retry_after_s == 120
    assert MARKER not in failure.message


async def test_server_error(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(500, text=MARKER))
    failure = await fetch_failure()
    assert failure.kind == ErrorKind.NETWORK
    assert failure.message == "Anthropic: HTTP 500"


async def test_connect_error(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(USAGE_URL).mock(side_effect=httpx.ConnectError(MARKER))
    failure = await fetch_failure()
    assert failure.kind == ErrorKind.NETWORK
    assert failure.message == "Anthropic: błąd połączenia (ConnectError)"


async def test_httpx_timeout(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(USAGE_URL).mock(side_effect=httpx.ReadTimeout(MARKER))
    failure = await fetch_failure()
    assert failure.kind == ErrorKind.NETWORK
    assert failure.message == "Anthropic: przekroczono czas odpowiedzi"


async def test_total_timeout(respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(anthropic_usage, "TOTAL_TIMEOUT_S", 0.01)

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return httpx.Response(200, json=BODY)

    respx_mock.get(USAGE_URL).mock(side_effect=slow)
    failure = await fetch_failure()
    assert failure.kind == ErrorKind.NETWORK
    assert failure.message == "Anthropic: przekroczono czas odpowiedzi"


async def test_html_instead_of_json(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, text=f"<html>{MARKER}</html>"))
    failure = await fetch_failure()
    assert failure.kind == ErrorKind.NETWORK
    assert failure.message == "Anthropic: odpowiedź nie jest JSON-em"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 500, 503])
async def test_error_body_not_in_message(respx_mock: respx.MockRouter, status: int) -> None:
    respx_mock.get(USAGE_URL).mock(
        return_value=httpx.Response(status, json={"error": {"message": MARKER, "token": TOKEN}})
    )
    failure = await fetch_failure()
    assert MARKER not in failure.message
    assert TOKEN not in failure.message
    assert failure.message.startswith("Anthropic: HTTP ")


# --- token never in logs (production log configuration at DEBUG) ----------------------------


@pytest.fixture
def real_logging(monkeypatch: pytest.MonkeyPatch) -> Iterator[io.StringIO]:
    """Production log configuration at DEBUG; returns the buffer with the handler's JSON lines.

    The handler gets its own buffer because pytest swaps `sys.stdout` between test phases. The
    module loggers are fresh and uncached for the test, so they do not keep this configuration.
    """
    root = logging.getLogger()
    root_level = root.level
    quiet = {name: logging.getLogger(name).level for name in ("httpx", "httpcore")}
    configure_logging("DEBUG")
    structlog.configure(cache_logger_on_first_use=False)
    for module in (http_errors, anthropic_usage):
        monkeypatch.setattr(module, "log", structlog.get_logger(module.__name__), raising=False)
    buffer = io.StringIO()
    [handler] = [h for h in root.handlers if h.get_name() == HANDLER_NAME]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(buffer)
    yield buffer
    structlog.reset_defaults()
    for old in [h for h in root.handlers if h.get_name() == HANDLER_NAME]:
        root.removeHandler(old)
    root.setLevel(root_level)
    for name, level in quiet.items():
        logging.getLogger(name).setLevel(level)


def responses() -> list[Any]:
    return [
        httpx.Response(200, json=BODY),
        httpx.Response(401, text=MARKER),
        httpx.Response(403, text=MARKER),
        httpx.Response(429, headers={"Retry-After": "120"}, text=MARKER),
        httpx.Response(500, text=MARKER),
        httpx.Response(200, text=f"<html>{MARKER}</html>"),
        httpx.ConnectError(MARKER),
        httpx.ReadTimeout(MARKER),
    ]


@pytest.mark.parametrize("outcome", responses(), ids=lambda o: type(o).__name__)
async def test_token_not_in_logs(
    respx_mock: respx.MockRouter,
    real_logging: io.StringIO,
    capsys: pytest.CaptureFixture[str],
    outcome: Any,
) -> None:
    if isinstance(outcome, Exception):
        respx_mock.get(USAGE_URL).mock(side_effect=outcome)
    else:
        respx_mock.get(USAGE_URL).mock(return_value=outcome)
    try:
        await fetch()
    except SourceFailure as failure:
        assert TOKEN not in failure.message
    captured = capsys.readouterr()
    logged = real_logging.getvalue()
    for text in (logged, captured.out, captured.err):
        assert TOKEN not in text
    if not isinstance(outcome, httpx.Response) or not outcome.is_success:
        assert logged, "błąd powinien trafić do logu"
