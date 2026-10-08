"""Klient limitów planu Claude (spec §7.11): endpoint, z którego korzysta `/usage` w Claude Code.

Klient dostaje sam token (odczyt pliku poświadczeń należy do `claude_credentials`) i zwraca surowy
JSON; mapowanie na temat `claude_usage` robi źródło. Komunikaty błędów składają się tylko z nazwy
usługi, kodu HTTP albo nazwy klasy wyjątku (`http_errors`).
"""

import asyncio
from typing import Any

import httpx

from deskstation.integrations.http_client import TIMEOUT, TOTAL_TIMEOUT_S
from deskstation.integrations.http_errors import check_response, json_body, transport_failure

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
