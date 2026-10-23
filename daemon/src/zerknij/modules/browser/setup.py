"""The browser wizard (plan S21): load the Chrome extension of this checkout unpacked, paste the API
token into its options, wait until it connects.

The module runs by default, so the wizard saves nothing; `ModuleParts.setup_state` is the
`BrowserHub`, which the wait reads. While the module does not run, the wait's line says why.
"""

import asyncio

from zerknij import paths
from zerknij.api.setup_steps import (
    TOKEN_BUTTON,
    extension_line,
    missing_extension_dir,
    not_running_line,
    show_api_token,
)
from zerknij.core.i18n import Message
from zerknij.core.setup import (
    ActionStep,
    CopyValue,
    InfoStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.modules.browser.hub import BrowserHub

__all__ = ["BROWSER_SETUP", "load_values", "wait_connected"]

# A section with `enabled: false` (`RESTART_REASON`): the panel turns it on and saves.
RESTART_HINT = "browser.setup.connected.restart"


async def load_values(ctx: SetupContext) -> tuple[CopyValue, ...] | StepOutcome:
    """The extension's directory, to paste into the "Load unpacked" file dialog; a failed line
    naming it when the daemon does not run from its checkout."""
    directory = paths.extensions_dir() / "chrome"
    if not await asyncio.to_thread(directory.is_dir):
        return missing_extension_dir(directory)
    return (CopyValue(Message("browser.setup.load.path"), str(directory)),)


async def wait_connected(ctx: SetupContext) -> WaitOutcome:
    """Done once the extension is connected; the line reads as `doctor`'s."""
    hub = ctx.state if isinstance(ctx.state, BrowserHub) else None
    if hub is None:
        return WaitOutcome(done=False, line=not_running_line(ctx, restart_hint=RESTART_HINT))
    return WaitOutcome(done=hub.connected, line=extension_line(hub))


BROWSER_SETUP = SetupSpec(
    steps=(
        InfoStep("load", values=load_values),
        ActionStep("token", show_api_token, button=TOKEN_BUTTON),
        WaitStep("connected", wait_connected),
    )
)
