"""Built-in modules of the daemon."""

from typing import Any

from zerknij.core.modules import Module
from zerknij.modules import atlassian, browser, claude, google, mail, weather

BUILTIN_MODULES: tuple[Module[Any, Any], ...] = (
    weather.MODULE,
    browser.MODULE,
    atlassian.MODULE,
    google.MODULE,
    claude.MODULE,
    mail.MODULE,
)
