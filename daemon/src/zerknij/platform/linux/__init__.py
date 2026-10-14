"""Linux implementation of the platform capabilities."""

from typing import Any

from zerknij.platform.base import Platform


def linux_platform(
    *,
    uid: int | None = None,
    system_bus_address: str | None = None,
    session_bus_address: str | None = None,
    **overrides: Any,
) -> Platform:
    """Every Linux capability; `overrides` replace individual ones by field name.

    `uid` and the bus addresses are test seams (`None`: the current user, the buses from the
    environment); the capabilities that use them come with later tasks.
    """
    return Platform(name="linux", **overrides)
