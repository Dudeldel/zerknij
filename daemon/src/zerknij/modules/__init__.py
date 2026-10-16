"""Built-in modules of the daemon, in registry order (also the doctor and topic order)."""

from typing import Any

from zerknij.core.modules import Module
from zerknij.modules import (
    atlassian,
    browser,
    claude,
    discord,
    google,
    macros,
    mail,
    media,
    mic,
    system,
    weather,
)

BUILTIN_MODULES: tuple[Module[Any, Any], ...] = (
    weather.MODULE,
    atlassian.MODULE,
    google.MODULE,
    claude.MODULE,
    browser.MODULE,
    mail.MODULE,
    media.MODULE,
    mic.MODULE,
    system.MODULE,
    discord.MODULE,
    macros.MODULE,
)
