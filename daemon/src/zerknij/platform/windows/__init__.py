"""Windows implementation of the platform capabilities.

Pure modules (`clock`, `paths`, `*_logic`) import nothing Windows-only and are tested on every
system; the others start with `assert sys.platform == "win32"`. This package is importable on
any system: `windows_platform()` imports the factory only on Windows.
"""

import sys
from typing import Any

from zerknij.platform.base import Platform


def windows_platform(**overrides: Any) -> Platform:
    """Every Windows capability; `overrides` replace individual ones by field name."""
    if sys.platform == "win32":
        from zerknij.platform.windows import factory

        return factory.build(**overrides)
    raise RuntimeError(f"Nieobsługiwana platforma: {sys.platform}")
