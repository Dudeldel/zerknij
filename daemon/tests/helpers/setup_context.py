"""`setup_context`: a wizard handler's `SetupContext` built by hand (no daemon)."""

from typing import Any, cast

from tests.helpers.clock import FakeClock
from zerknij.core.setup import SetupContext


def setup_context(owner: str, **fields: Any) -> SetupContext:
    """A context of `owner` with nothing running; `fields` replace any of its fields."""
    unused = cast(Any, None)
    values: dict[str, Any] = {
        "owner": owner,
        "draft": {},
        "draft_secrets": {},
        "inputs": {},
        "secrets": None,
        "config": None,
        "state": None,
        "http": unused,
        "platform": unused,
        "services": {},
        "store": unused,
        "clock": FakeClock(),
        "client_url": "http://127.0.0.1:8765",
        "language": "pl",
        "disabled": None,
    }
    values.update(fields)
    return SetupContext(**values)
