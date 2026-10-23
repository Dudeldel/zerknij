"""Wizard steps the extension wizards share (plan S21): the API token on request, and the lines of
an extension's wait.

`show_api_token` is the one place the API token reaches the settings panel (plan note 9): an
action whose button the user presses ("Pokaż token", `TOKEN_BUTTON`) to paste the token into an
extension's options. It answers through the wizard engine, behind the panel's cookie session, as a
`CopyValue(secret=True)`: kept out of every repr, never logged, and the panel shows it once without
storing it. Errors name the token file, never its content.
"""

import asyncio
from dataclasses import replace
from pathlib import Path

from zerknij import paths
from zerknij.api.auth import TokenFileError, read_api_token
from zerknij.core.checks import Check
from zerknij.core.clock import TZ
from zerknij.core.i18n import Message
from zerknij.core.setup import CopyValue, SetupContext, StepOutcome
from zerknij.hubs.base import ExtensionHub

__all__ = [
    "ADDRESS_LABEL",
    "RESTART_REASON",
    "TOKEN_BUTTON",
    "TOKEN_LABEL",
    "daemon_ws_url",
    "extension_line",
    "missing_extension_dir",
    "not_running_line",
    "show_api_token",
]

# Core texts: the button of a token step and the labels of the values it shows.
TOKEN_BUTTON = "wizard.show_token"
TOKEN_LABEL = "wizard.api_token"
ADDRESS_LABEL = "wizard.daemon_address"
# The one loader reason a step of the panel can cure (a section with `enabled: false`); the
# wizard's hint says how.
RESTART_REASON = "disabled.switched_off"
# As `doctor` prints since when an extension is disconnected.
SINCE = "%Y-%m-%d %H:%M"


def daemon_ws_url(client_url: str) -> str:
    """The daemon's address as the extensions' options take it (`ws://` or `wss://`)."""
    scheme, separator, rest = client_url.partition("://")
    ws = {"http": "ws", "https": "wss"}.get(scheme, scheme)
    return f"{ws}{separator}{rest}".rstrip("/")


def missing_extension_dir(path: Path) -> StepOutcome:
    """A failed step for an extension directory that is not there (a daemon installed without its
    checkout, e.g. not editable), naming the directory."""
    line = Check(
        "check_name.extensions_dir", False, "check.extensions_dir_missing", {"path": str(path)}
    )
    return StepOutcome(ok=False, lines=(line,))


async def show_api_token(ctx: SetupContext) -> StepOutcome:
    """The daemon's address and the API token (a secret value) to copy into an extension's
    options; a missing or open token file gives `doctor`'s line instead."""
    path = paths.api_token_file()
    try:
        token = await asyncio.to_thread(read_api_token, path)
    except FileNotFoundError:
        line = Check("check_name.api_token", False, "check.token_missing", {"path": str(path)})
        return StepOutcome(ok=False, lines=(line,))
    except TokenFileError as exc:
        # The message names the file and what is wrong with it, never the content.
        line = Check("check_name.api_token", False, "check.message", {"message": str(exc)})
        return StepOutcome(ok=False, lines=(line,))
    address = CopyValue(Message(ADDRESS_LABEL), daemon_ws_url(ctx.client_url))
    secret = CopyValue(Message(TOKEN_LABEL), token, secret=True)
    return StepOutcome(ok=True, values=(address, secret))


def extension_line(hub: ExtensionHub) -> Check:
    """`doctor`'s line for an extension: connected with its version, or since when it is not
    (named by the hub's key, as there)."""
    health = hub.health()
    name = {"name": hub.name}
    if health.connected:
        params = {"version": str(health.version)}
        return Check(
            "check_name.extension", True, "check.extension_connected", params, name_params=name
        )
    # The hub always knows since when (from its start, or its last disconnect).
    since = "?" if health.since is None else health.since.astimezone(TZ).strftime(SINCE)
    return Check(
        "check_name.extension",
        False,
        "check.extension_disconnected",
        {"since": since},
        name_params=name,
    )


def not_running_line(ctx: SetupContext, *, restart_hint: str) -> Check | None:
    """Why the owner's module does not run (the loader's reason), or None while it runs (or the
    reason is unknown). A switched-off section gets `restart_hint`."""
    reason = ctx.disabled
    if reason is None:
        return None
    line = Check.from_message("check_name.module", False, reason, {"id": ctx.owner})
    if reason.code == RESTART_REASON:
        line = replace(line, hint_code=restart_hint)
    return line
