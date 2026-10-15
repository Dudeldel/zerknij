"""Built-in modules of the daemon."""

from typing import Any

from zerknij.core.modules import Module
from zerknij.modules import weather

BUILTIN_MODULES: tuple[Module[Any, Any], ...] = (weather.MODULE,)
