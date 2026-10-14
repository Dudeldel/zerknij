"""A `Platform` for tests: no DBus, only the capabilities a test passes."""

from typing import Any

from zerknij.platform import Platform


def fake_platform(**capabilities: Any) -> Platform:
    return Platform(name="test", **capabilities)
