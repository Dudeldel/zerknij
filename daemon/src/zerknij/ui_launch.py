"""`zerknij ui` (display, spec display §3.2): an 800x480 Chrome window with the display client.

The token does not go into Chrome's argv (the process list is visible to other users of the
machine). Chrome gets the address of the `ui-start.html` file (owner-only, in the state directory),
which redirects to the daemon's `/ui/?token=…`. The file stays on disk: Chrome reads it after the
program starts.
"""

import json
import os
import secrets
from pathlib import Path
from urllib.parse import quote

from zerknij import paths
from zerknij.api.ui import MISSING_UI_MESSAGE
from zerknij.config import Config
from zerknij.modules.browser import BROWSER_SECTION, NO_BROWSER_MESSAGE
from zerknij.platform import private_files
from zerknij.platform.launcher import AppLauncher

UI_START_FILE = "ui-start.html"
WINDOW_SIZE = "800,480"

__all__ = ["MISSING_UI_MESSAGE", "UI_START_FILE", "UiLaunchError", "open_ui"]


class UiLaunchError(Exception):
    """The display cannot be opened; the message only from constants and file names (without the
    token).
    """


def _start_page(url: str) -> str:
    # `<` escaped as `\u003c`, so that the address cannot close the <script> tag.
    literal = json.dumps(url).replace("<", "\\u003c")
    return f"<script>location.replace({literal})</script>\n"


def _write_private_atomic(target: Path, text: str) -> None:
    """Write through a temporary owner-only file in the same directory and `os.replace`."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            private_files.restrict(temp)  # before the token is written
            handle.write(text)
        os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


async def open_ui(config: Config, token: str, *, launcher: AppLauncher) -> Path:
    """Writes `ui-start.html` and starts Chrome in an app window; returns the file path."""
    ui_dir = config.ui.dir
    if ui_dir is None or not (ui_dir / "index.html").is_file():
        raise UiLaunchError(MISSING_UI_MESSAGE)
    # The browser comes first: without one there is no point in writing the token to a file.
    # The browser module switched off (`enabled: false`) still leaves the default command.
    browser = config.section(BROWSER_SECTION) or BROWSER_SECTION.model()
    command = browser.chrome_command or launcher.browser_command()
    if command is None:
        raise UiLaunchError(NO_BROWSER_MESSAGE)
    start = paths.state_dir() / UI_START_FILE
    url = f"{config.api.client_url}/ui/?token={quote(token, safe='')}"
    try:
        _write_private_atomic(start, _start_page(url))
    except OSError as exc:
        raise UiLaunchError(f"Nie można zapisać {start}: {exc.strerror}") from exc
    await launcher.launch([*command, f"--app={start.as_uri()}", f"--window-size={WINDOW_SIZE}"])
    return start
