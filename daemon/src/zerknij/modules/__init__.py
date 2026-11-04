"""Built-in modules of the daemon, in registry order (also the doctor and topic order), and the
module template.
"""

from typing import Any

from zerknij.core.modules import Module
from zerknij.modules import (
    _template,
    atlassian,
    browser,
    claude,
    codex,
    discord,
    google,
    macros,
    mail,
    media,
    mic,
    system,
    tray,
    weather,
)

BUILTIN_MODULES: tuple[Module[Any, Any], ...] = (
    weather.MODULE,
    atlassian.MODULE,
    google.MODULE,
    claude.MODULE,
    codex.MODULE,
    browser.MODULE,
    mail.MODULE,
    media.MODULE,
    mic.MODULE,
    system.MODULE,
    discord.MODULE,
    macros.MODULE,
    tray.MODULE,
)

# The module template (`modules/_template/`, manifest id `example`) to copy for a new module. Never
# registered: it never runs, never shows in `doctor` and never enters `protocol/schema.json`; its
# tests and `tests/test_module_contract.py` keep it working as the core evolves.
TEMPLATE_MODULE: Module[Any, Any] = _template.MODULE
