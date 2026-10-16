"""Built-in modules of the daemon."""

from typing import Any

from zerknij.core.modules import Module
from zerknij.modules import browser, weather

BUILTIN_MODULES: tuple[Module[Any, Any], ...] = (weather.MODULE, browser.MODULE)
