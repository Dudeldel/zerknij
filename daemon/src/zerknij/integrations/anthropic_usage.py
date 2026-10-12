"""Claude plan limits client (spec §7.11): the endpoint used by `/usage` in Claude Code.

The client receives just the token (reading the credentials file belongs to
`claude_credentials`) and returns raw JSON; mapping to the `claude_usage` topic is done by the
source. Error messages consist only of the service name, the HTTP code or the exception class
name (`http_errors`).
"""

import asyncio
from typing import Any

import httpx

from zerknij.integrations.http_client import TIMEOUT, TOTAL_TIMEOUT_S
from zerknij.integrations.http_errors import check_response, json_body, transport_failure

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
ANTHROPIC_BETA = "oauth-2025-04-20"
SERVICE = "Anthropic"


class AnthropicUsageClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def fetch(self, access_token: str) -> Any:
        headers = {"Authorization": f"Bearer {access_token}", "anthropic-beta": ANTHROPIC_BETA}
        try:
            async with asyncio.timeout(TOTAL_TIMEOUT_S):
                response = await self._http.get(USAGE_URL, headers=headers, timeout=TIMEOUT)
        except (httpx.RequestError, TimeoutError) as exc:
            raise transport_failure(exc, SERVICE) from exc
        check_response(response, SERVICE)
        return json_body(response, SERVICE)
