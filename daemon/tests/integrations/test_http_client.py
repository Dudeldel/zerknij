"""Fabryka klienta HTTP: nagłówek User-Agent i limity czasu z spec §11."""

import httpx

from deskstation import __version__
from deskstation.integrations import http_client, openmeteo
from deskstation.integrations.http_client import TIMEOUT, TOTAL_TIMEOUT_S, make_http_client


async def test_client_has_user_agent_and_timeout() -> None:
    async with make_http_client() as client:
        assert client.headers["User-Agent"] == f"deskstation/{__version__}"
        assert client.timeout == TIMEOUT
    assert TIMEOUT == httpx.Timeout(10.0, connect=5.0)
    assert TOTAL_TIMEOUT_S == 10.0


def test_openmeteo_uses_shared_limits() -> None:
    assert openmeteo.TIMEOUT is http_client.TIMEOUT
    assert openmeteo.TOTAL_TIMEOUT_S == http_client.TOTAL_TIMEOUT_S
