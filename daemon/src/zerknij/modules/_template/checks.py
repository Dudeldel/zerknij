"""The module's `zerknij doctor` line: change what the check reads and how it reports it."""

from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.modules._template.client import ExampleClient
from zerknij.modules._template.source import parse_items


async def check_example(client: ExampleClient) -> list[Check]:
    try:
        items = parse_items(await client.fetch_status())
    except SourceFailure as exc:
        return [Check("example.check_name", False, "check.message", {"message": exc.message})]
    return [Check("example.check_name", True, "example.check.items", {"count": len(items)})]
