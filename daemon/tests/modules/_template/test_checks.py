"""`doctor` line of the module template."""

import httpx
import respx
from pydantic import SecretStr

from tests.modules._template.test_source import URL, item, status_body
from zerknij.core.checks import Check
from zerknij.modules._template.checks import check_example
from zerknij.modules._template.client import ExampleClient


async def test_ok_line_reports_the_item_count(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(200, json=status_body(item(1), item(2))))
    async with httpx.AsyncClient() as http:
        checks = await check_example(ExampleClient(http, URL, SecretStr("t" * 24)))
    assert checks == [Check("example", True, "elementów: 2")]


async def test_error_line_has_only_the_constant_message(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(503, text="SEKRET"))
    async with httpx.AsyncClient() as http:
        checks = await check_example(ExampleClient(http, URL, SecretStr("t" * 24)))
    assert checks == [Check("example", False, "Example: HTTP 503")]
