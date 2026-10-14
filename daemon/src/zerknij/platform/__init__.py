"""Platform layer: OS-specific code behind capability interfaces (issue #19)."""

import sys

from zerknij.platform.base import Capability, Platform
from zerknij.platform.linux import linux_platform

__all__ = ["Capability", "Platform", "current_platform"]


def current_platform() -> Platform:
    """The platform of the running system."""
    if sys.platform.startswith("linux"):
        return linux_platform()
    raise RuntimeError(f"Nieobsługiwana platforma: {sys.platform}")
