"""HTTP client of the service: change the service name, the request and its authentication here.

Error messages reach the `health` topic, which is visible while the screen is locked, so they are
built only from constants: the service name, the HTTP status and the exception class name
(`core.http_errors`). Response content goes only to the log.
"""

import asyncio
from typing import Any

import httpx
from pydantic import SecretStr

from zerknij.core.http import TIMEOUT, TOTAL_TIMEOUT_S
from zerknij.core.http_errors import check_response, json_body, transport_failure

SERVICE = "Example"


class ExampleClient:
    def __init__(self, http: httpx.AsyncClient, url: str, token: SecretStr) -> None:
        self._http = http  # from `ctx.http()`: the daemon's User-Agent and timeouts, closed by it
        self._url = url
        self._token = token

    async def fetch_status(self) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token.get_secret_value()}"}
        try:
            async with asyncio.timeout(TOTAL_TIMEOUT_S):
                response = await self._http.get(self._url, headers=headers, timeout=TIMEOUT)
        except (httpx.RequestError, TimeoutError) as exc:
            raise transport_failure(exc, SERVICE) from exc
        check_response(response, SERVICE)
        body: dict[str, Any] = json_body(response, SERVICE)
        return body
